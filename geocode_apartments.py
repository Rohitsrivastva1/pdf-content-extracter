#!/usr/bin/env python3
"""
Geocode apartment/lot marks → Excel (cost-effective).

Builds addresses as:  Apartment {number}, {street}, Canada
Dedupes unique (number, street), caches results on disk, and defaults to
free Nominatim so re-runs / retries do not burn Google quota.

Usage:
    python3 geocode_apartments.py
    python3 geocode_apartments.py --provider nominatim   # default, $0
    python3 geocode_apartments.py --provider google      # uses GOOGLE_MAPS_API_KEY
    python3 geocode_apartments.py --limit 20             # smoke test
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path

import certifi
import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from shared.env import get_google_maps_api_key
from shared.geocode import GOOGLE_GEOCODE_URL

BASE = Path(__file__).resolve().parent
DEFAULT_APTS = BASE / "output" / "apartment_marks" / "apartments.json"
DEFAULT_OUT_DIR = BASE / "output" / "apartment_geocode"
CACHE_NAME = "geocode_cache.json"
EXCEL_NAME = "apartment_geocode.xlsx"
JSON_NAME = "apartment_geocode.json"


def load_geocode_region() -> tuple[str, list[str]]:
    cfg_path = BASE / "configs" / "map_config.yaml"
    suffix = "Canada"
    fallbacks: list[str] = []
    if cfg_path.exists():
        try:
            raw = yaml.safe_load(cfg_path.read_text()) or {}
            geo = raw.get("geocode") or {}
            suffix = (geo.get("region_suffix") or suffix).strip() or suffix
            fallbacks = [str(x).strip() for x in (geo.get("region_fallbacks") or []) if str(x).strip()]
        except Exception:
            pass
    return suffix, fallbacks


def apartment_label(number: int, street: str) -> str:
    """User-facing address string."""
    return f"Apartment {number}, {street}, Canada"


def build_queries(number: int, street: str, region_suffix: str, fallbacks: list[str]) -> list[str]:
    """
    Ordered queries — fewest calls that still hit well.
    Always keep a city/region qualifier when configured (bare ", Canada"
    matches wrong cities across the country).
    """
    street = (street or "").strip()
    label = apartment_label(number, street)
    civic = f"{number} {street}"
    queries: list[str | None] = [
        f"{civic}, {region_suffix}" if region_suffix else None,
        f"Apartment {number}, {street}, {region_suffix}" if region_suffix else None,
        label if not region_suffix else None,
    ]
    for fb in fallbacks:
        queries.append(f"{civic}, {fb}")
        queries.append(f"Apartment {number}, {street}, {fb}")
    # Last resort only if no region configured
    if not region_suffix and not fallbacks:
        queries.append(label)
        queries.append(f"{civic}, Canada")
        queries.append(civic)

    seen: set[str] = set()
    out: list[str] = []
    for q in queries:
        if not q or q in seen:
            continue
        seen.add(q)
        out.append(q)
    return out


def load_gps_bbox() -> tuple[float, float, float, float] | None:
    """Optional [south, north, west, east] gate from map_config.yaml."""
    cfg_path = BASE / "configs" / "map_config.yaml"
    if not cfg_path.exists():
        return None
    try:
        raw = yaml.safe_load(cfg_path.read_text()) or {}
        bb = (raw.get("geocode") or {}).get("gps_bbox")
        if bb and len(bb) == 4:
            return tuple(float(x) for x in bb)  # type: ignore[return-value]
    except Exception:
        pass
    return None


def in_gps_bbox(lat: float, lon: float, bbox: tuple[float, float, float, float] | None) -> bool:
    if bbox is None:
        return True
    south, north, west, east = bbox
    return south <= lat <= north and west <= lon <= east


def load_apartments(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("apartments") or []
    # Dedupe by (number, street) — keep first PDF occurrence
    seen: set[tuple[int, str]] = set()
    unique: list[dict] = []
    for a in rows:
        street = (a.get("street") or "").strip()
        if not street:
            continue
        key = (int(a["number"]), street)
        if key in seen:
            continue
        seen.add(key)
        unique.append(a)
    return unique


def load_cache(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_cache(path: Path, cache: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")


def _google_lookup(query: str, api_key: str) -> dict:
    params = urllib.parse.urlencode({"address": query, "key": api_key})
    url = f"{GOOGLE_GEOCODE_URL}?{params}"
    ctx = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, context=ctx, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def is_house_level_geocode(
    number: int | str | None,
    *,
    formatted_address: str = "",
    location_type: str = "",
    raw: dict | None = None,
) -> bool:
    """
    True when the hit looks like a specific civic address, not a street centroid.

    Nominatim often returns the road geometry for missing house numbers; those
    collapse many apartments onto one lat/lng and wreck the affine fit.
    """
    num = str(number).strip() if number is not None else ""
    addr = formatted_address or ""
    lt = (location_type or "").strip().upper()

    # Google precision grades that are house / interpolated range
    if lt in {"ROOFTOP", "RANGE_INTERPOLATED"}:
        return True

    # Nominatim addressdetails house_number
    if raw and isinstance(raw.get("address"), dict):
        hn = str(raw["address"].get("house_number") or "").strip()
        if hn and (not num or hn == num or hn.split("-")[0] == num):
            return True

    # House number appears as an early token in the display address
    if num:
        tokens = re.findall(r"[A-Za-z0-9']+", addr)
        if num in tokens[:5]:
            return True
        # "Apartment 32, ..." style
        if re.search(rf"\b(?:apartment|apt|unit|#)\s*{re.escape(num)}\b", addr, re.I):
            return True

    # Explicit OSM house feature type
    if (location_type or "").lower() in {"house", "building", "residential_building"}:
        if num and num in addr:
            return True

    return False


def _nominatim_lookup(query: str) -> dict | None:
    from geopy.geocoders import Nominatim

    ctx = ssl.create_default_context(cafile=certifi.where())
    geo = Nominatim(user_agent="hh-apartment-geocode-v1", ssl_context=ctx)
    time.sleep(1.1)  # Nominatim usage policy
    loc = geo.geocode(query, addressdetails=True, exactly_one=True)
    if not loc:
        return None
    raw = loc.raw if isinstance(loc.raw, dict) else {}
    return {
        "lat": float(loc.latitude),
        "lon": float(loc.longitude),
        "formatted_address": loc.address,
        "place_id": str(raw.get("place_id") or raw.get("osm_id") or ""),
        "location_type": raw.get("type") or raw.get("class") or "",
        "raw": raw,
    }


def geocode_one(
    queries: list[str],
    *,
    provider: str,
    api_key: str | None,
    house_number: int | str | None = None,
) -> dict:
    """
    Try queries in order. Returns a result dict (success or failure).
    One successful *house-level* hit stops further queries (cost control).
    Street-centroid hits are skipped so Google fallback can recover.
    """
    last_status = "ZERO_RESULTS"
    last_error = ""
    attempts: list[dict] = []
    saw_street_level = False

    for query in queries:
        attempt = {"query": query, "provider": provider}
        try:
            if provider == "google":
                if not api_key:
                    return {
                        "ok": False,
                        "status": "NO_API_KEY",
                        "error": "GOOGLE_MAPS_API_KEY missing",
                        "attempts": attempts,
                    }
                data = _google_lookup(query, api_key)
                time.sleep(0.12)
                status = data.get("status") or "UNKNOWN"
                attempt["status"] = status
                attempts.append(attempt)
                last_status = status
                if status == "OK" and data.get("results"):
                    r0 = data["results"][0]
                    loc = r0["geometry"]["location"]
                    formatted = r0.get("formatted_address") or ""
                    loc_type = (r0.get("geometry") or {}).get("location_type") or ""
                    if not is_house_level_geocode(
                        house_number,
                        formatted_address=formatted,
                        location_type=loc_type,
                    ):
                        attempt["status"] = "STREET_LEVEL"
                        saw_street_level = True
                        last_status = "STREET_LEVEL"
                        last_error = "geocode hit is street centroid, not house"
                        continue
                    return {
                        "ok": True,
                        "status": status,
                        "provider": "google",
                        "query_used": query,
                        "lat": float(loc["lat"]),
                        "lon": float(loc["lng"]),
                        "formatted_address": formatted,
                        "place_id": r0.get("place_id") or "",
                        "location_type": loc_type,
                        "partial_match": bool(r0.get("partial_match")),
                        "house_level": True,
                        "attempts": attempts,
                    }
                last_error = data.get("error_message") or status
                if status in {"OVER_QUERY_LIMIT", "REQUEST_DENIED", "INVALID_REQUEST"}:
                    break
            else:
                hit = _nominatim_lookup(query)
                attempt["status"] = "OK" if hit else "ZERO_RESULTS"
                attempts.append(attempt)
                if hit:
                    if not is_house_level_geocode(
                        house_number,
                        formatted_address=hit["formatted_address"],
                        location_type=hit["location_type"],
                        raw=hit.get("raw"),
                    ):
                        attempt["status"] = "STREET_LEVEL"
                        saw_street_level = True
                        last_status = "STREET_LEVEL"
                        last_error = "geocode hit is street centroid, not house"
                        continue
                    return {
                        "ok": True,
                        "status": "OK",
                        "provider": "nominatim",
                        "query_used": query,
                        "lat": hit["lat"],
                        "lon": hit["lon"],
                        "formatted_address": hit["formatted_address"],
                        "place_id": hit["place_id"],
                        "location_type": hit["location_type"],
                        "partial_match": False,
                        "house_level": True,
                        "attempts": attempts,
                    }
                last_status = "ZERO_RESULTS"
        except Exception as exc:
            attempt["status"] = "ERROR"
            attempt["error"] = str(exc)
            attempts.append(attempt)
            last_status = "ERROR"
            last_error = str(exc)

    if saw_street_level and last_status == "STREET_LEVEL":
        return {
            "ok": False,
            "status": "STREET_LEVEL",
            "error": last_error or "street-level geocode only",
            "provider": provider,
            "attempts": attempts,
        }

    return {
        "ok": False,
        "status": last_status,
        "error": last_error,
        "provider": provider,
        "attempts": attempts,
    }


def write_excel(rows: list[dict], path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Apartment Geocode"

    headers = [
        "Apartment",
        "Number",
        "Street",
        "Query Used",
        "Provider",
        "Status",
        "Latitude",
        "Longitude",
        "Formatted Address",
        "Place ID",
        "Location Type",
        "Partial Match",
        "In Plan Bbox",
        "Cached",
        "Google Maps",
        "PDF X",
        "PDF Y",
        "Page",
        "Attempts",
        "Error",
    ]
    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(1, col, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    for i, row in enumerate(rows, 2):
        lat, lon = row.get("lat"), row.get("lon")
        maps = ""
        if lat is not None and lon is not None:
            maps = f"https://www.google.com/maps?q={lat},{lon}"
        values = [
            row.get("apartment") or "",
            row.get("number"),
            row.get("street") or "",
            row.get("query_used") or "",
            row.get("provider") or "",
            row.get("status") or "",
            lat,
            lon,
            row.get("formatted_address") or "",
            row.get("place_id") or "",
            row.get("location_type") or "",
            "Y" if row.get("partial_match") else "",
            row.get("in_plan_bbox") or "",
            "Y" if row.get("cached") else "",
            maps,
            row.get("pdf_x"),
            row.get("pdf_y"),
            row.get("page"),
            row.get("attempts_count"),
            row.get("error") or "",
        ]
        for col, val in enumerate(values, 1):
            ws.cell(i, col, val)

    widths = [36, 10, 20, 48, 12, 12, 12, 12, 48, 28, 14, 10, 12, 8, 40, 10, 10, 8, 10, 28]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows) + 1)}"

    # Summary sheet
    ok = sum(1 for r in rows if r.get("status") == "OK")
    cached = sum(1 for r in rows if r.get("cached"))
    providers = {}
    for r in rows:
        p = r.get("provider") or "?"
        providers[p] = providers.get(p, 0) + 1
    summary = wb.create_sheet("Summary", 0)
    summary["A1"] = "Apartment geocode summary"
    summary["A1"].font = Font(bold=True, size=14)
    summary["A3"] = "Total unique addresses"
    summary["B3"] = len(rows)
    summary["A4"] = "Geocoded OK"
    summary["B4"] = ok
    summary["A5"] = "Failed"
    summary["B5"] = len(rows) - ok
    summary["A6"] = "Served from cache"
    summary["B6"] = cached
    summary["A7"] = "Providers"
    summary["B7"] = ", ".join(f"{k}={v}" for k, v in sorted(providers.items()))
    summary["A9"] = "Cost note"
    summary["B9"] = (
        "Default provider is Nominatim (free). Google is only used with --provider google; "
        "results are cached so repeats cost $0."
    )
    summary.column_dimensions["A"].width = 28
    summary.column_dimensions["B"].width = 80

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Geocode apartment marks → Excel (cached)")
    parser.add_argument("--apartments", type=Path, default=DEFAULT_APTS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--provider",
        choices=("nominatim", "google"),
        default="nominatim",
        help="nominatim = free (default); google = GOOGLE_MAPS_API_KEY",
    )
    parser.add_argument("--limit", type=int, default=0, help="Geocode only first N unique addresses")
    parser.add_argument("--no-cache", action="store_true", help="Ignore disk cache")
    parser.add_argument("--refresh", action="store_true", help="Re-geocode even if cached")
    parser.add_argument(
        "--gate-bbox",
        action="store_true",
        help="Reject results outside configs/map_config.yaml gps_bbox (default: keep, flag in Excel)",
    )
    parser.add_argument(
        "--fallback-google",
        action="store_true",
        help="If Nominatim fails, try Google once (only for misses — cheapest Google use)",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="Shared geocode cache JSON (default: <out>/geocode_cache.json)",
    )
    args = parser.parse_args()

    if not args.apartments.exists():
        print(f"Apartments file not found: {args.apartments}")
        print("Run: python3 mark_apartments.py --page 1")
        return 1

    region_suffix, fallbacks = load_geocode_region()
    gps_bbox = load_gps_bbox()
    apts = load_apartments(args.apartments)
    if args.limit and args.limit > 0:
        apts = apts[: args.limit]

    cache_path = args.cache or (args.out / CACHE_NAME)
    cache = {} if args.no_cache else load_cache(cache_path)

    google_key = get_google_maps_api_key() if (args.provider == "google" or args.fallback_google) else None
    if args.provider == "google" and not google_key:
        print("GOOGLE_MAPS_API_KEY not set — falling back to Nominatim (free).")
        args.provider = "nominatim"
    if args.fallback_google and not google_key:
        print("Warning: --fallback-google requested but no GOOGLE_MAPS_API_KEY — skipped.")
        args.fallback_google = False

    print(f"Unique apartments: {len(apts)}")
    print(f"Provider: {args.provider}")
    print(f"Region bias: {region_suffix}")
    print(f"GPS bbox: {gps_bbox or 'off'}  (gate={'on' if args.gate_bbox else 'flag only'})")
    print(f"Google fallback: {'on' if args.fallback_google else 'off'}")
    print(f"Cache: {cache_path} ({'off' if args.no_cache else f'{len(cache)} entries'})")

    results: list[dict] = []
    api_calls = 0
    cache_hits = 0
    google_calls = 0

    def finalize_row(row: dict) -> dict:
        lat, lon = row.get("lat"), row.get("lon")
        if lat is not None and lon is not None:
            inside = in_gps_bbox(float(lat), float(lon), gps_bbox)
            row["in_plan_bbox"] = "Y" if inside else "N"
            if args.gate_bbox and row.get("status") in {"OK", "OUTSIDE_BBOX"} and not inside:
                row["status"] = "OUTSIDE_BBOX"
                row["error"] = f"outside gps_bbox {gps_bbox}"
            elif row.get("status") == "OUTSIDE_BBOX" and not args.gate_bbox:
                row["status"] = "OK"
                row["error"] = ""
        else:
            row["in_plan_bbox"] = ""
        return row

    for i, a in enumerate(apts, 1):
        number = int(a["number"])
        street = (a.get("street") or "").strip()
        label = apartment_label(number, street)
        cache_key = f"{args.provider}|{number}|{street.lower()}"

        row = {
            "apartment": label,
            "number": number,
            "street": street,
            "pdf_x": a.get("pdf_x"),
            "pdf_y": a.get("pdf_y"),
            "page": a.get("page"),
            "cached": False,
        }

        cached_hit = None
        if not args.refresh and cache_key in cache:
            cached_hit = dict(cache[cache_key])
            st = cached_hit.get("status")
            if st == "ERROR":
                cached_hit = None
            elif args.fallback_google and st in {"ZERO_RESULTS", "STREET_LEVEL"}:
                cached_hit = None  # retry misses / street centroids with Google
            elif st in {"OK", "OUTSIDE_BBOX"} and not is_house_level_geocode(
                number,
                formatted_address=cached_hit.get("formatted_address") or "",
                location_type=cached_hit.get("location_type") or "",
            ):
                # Legacy cache entries that stored street centroids as OK
                if args.fallback_google and google_key:
                    cached_hit = None
                else:
                    cached_hit["status"] = "STREET_LEVEL"
                    cached_hit["error"] = "street-level geocode only"
                    cached_hit["lat"] = None
                    cached_hit["lon"] = None

        if cached_hit is not None:
            row.update(cached_hit)
            row["cached"] = True
            finalize_row(row)
            cache_hits += 1
            results.append(row)
            print(f"  [{i}/{len(apts)}] cache  {label}  [{row.get('status')}]")
            continue

        queries = build_queries(number, street, region_suffix, fallbacks)
        print(f"  [{i}/{len(apts)}] geocode {label} …", flush=True)
        geo = geocode_one(
            queries,
            provider=args.provider,
            api_key=google_key,
            house_number=number,
        )
        api_calls += len(geo.get("attempts") or [])

        if (
            not geo.get("ok")
            and args.fallback_google
            and args.provider != "google"
            and google_key
        ):
            reason = "street-level" if geo.get("status") == "STREET_LEVEL" else "miss"
            print(f"       Nominatim {reason} → Google fallback …", flush=True)
            geo_g = geocode_one(
                queries[:2],
                provider="google",
                api_key=google_key,
                house_number=number,
            )
            n_att = len(geo_g.get("attempts") or [])
            api_calls += n_att
            google_calls += n_att
            if geo_g.get("ok"):
                geo = geo_g

        row["status"] = geo.get("status")
        row["provider"] = geo.get("provider") or args.provider
        row["query_used"] = geo.get("query_used") or ""
        row["attempts_count"] = len(geo.get("attempts") or [])
        row["error"] = geo.get("error") or ""
        if geo.get("ok"):
            row["lat"] = geo["lat"]
            row["lon"] = geo["lon"]
            row["formatted_address"] = geo.get("formatted_address") or ""
            row["place_id"] = geo.get("place_id") or ""
            row["location_type"] = geo.get("location_type") or ""
            row["partial_match"] = geo.get("partial_match")
            row["house_level"] = True
            finalize_row(row)
            print(
                f"       {row['status']}  {row['lat']:.6f},{row['lon']:.6f}  "
                f"via {(row.get('query_used') or '')[:60]}"
            )
        else:
            row["lat"] = None
            row["lon"] = None
            row["house_level"] = False
            finalize_row(row)
            print(f"       FAIL ({row['status']}) {row['error']}")

        cache[cache_key] = {
            "apartment": label,
            "number": number,
            "street": street,
            "status": row["status"],
            "provider": row["provider"],
            "query_used": row.get("query_used") or "",
            "lat": row.get("lat"),
            "lon": row.get("lon"),
            "formatted_address": row.get("formatted_address") or "",
            "place_id": row.get("place_id") or "",
            "location_type": row.get("location_type") or "",
            "partial_match": row.get("partial_match"),
            "house_level": bool(row.get("house_level")),
            "in_plan_bbox": row.get("in_plan_bbox") or "",
            "attempts_count": row.get("attempts_count"),
            "error": row.get("error") or "",
        }
        if i % 5 == 0:
            save_cache(cache_path, cache)
        results.append(row)

    save_cache(cache_path, cache)

    excel_path = args.out / EXCEL_NAME
    json_path = args.out / JSON_NAME
    write_excel(results, excel_path)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(
            {
                "source_apartments": str(args.apartments),
                "provider": args.provider,
                "region_suffix": region_suffix,
                "unique_addresses": len(results),
                "ok": sum(1 for r in results if r.get("status") == "OK"),
                "api_attempt_calls": api_calls,
                "google_fallback_calls": google_calls,
                "cache_hits": cache_hits,
                "results": results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    ok = sum(1 for r in results if r.get("status") == "OK")
    print(f"\nDone: {ok}/{len(results)} geocoded")
    print(
        f"API attempts this run: {api_calls}  |  cache hits: {cache_hits}"
        f"  |  Google fallback calls: {google_calls}"
    )
    print(f"Excel → {excel_path}")
    print(f"JSON  → {json_path}")
    print(f"Cache → {cache_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
