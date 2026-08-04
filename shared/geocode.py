"""Geocoding helpers: Google Maps Geocoding API (preferred) or Nominatim fallback."""

from __future__ import annotations

import json
import ssl
import time
import urllib.parse
import urllib.request

import certifi
from geopy.geocoders import Nominatim

from shared.env import get_google_maps_api_key

GOOGLE_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"


def geocode_google(query: str, api_key: str) -> tuple[float, float] | None:
    """Geocode an address/intersection via Google Geocoding API."""
    params = urllib.parse.urlencode({"address": query, "key": api_key})
    url = f"{GOOGLE_GEOCODE_URL}?{params}"
    ctx = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(url, context=ctx, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"  Google geocode error: {exc}")
        return None

    status = data.get("status")
    if status != "OK" or not data.get("results"):
        err = data.get("error_message") or status or "no results"
        print(f"  Google geocode failed ({err}): {query}")
        return None

    loc = data["results"][0]["geometry"]["location"]
    return float(loc["lat"]), float(loc["lng"])


def geocode_nominatim(query: str, geolocator: Nominatim | None = None) -> tuple[float, float] | None:
    """Geocode via OpenStreetMap Nominatim."""
    if geolocator is None:
        ctx = ssl.create_default_context(cafile=certifi.where())
        geolocator = Nominatim(user_agent="hh-telecom-gis-control-points-v1", ssl_context=ctx)
    time.sleep(1.1)
    try:
        loc = geolocator.geocode(query)
    except Exception as exc:
        print(f"  Nominatim error: {exc}")
        return None
    if not loc:
        return None
    return float(loc.latitude), float(loc.longitude)


def geocode_address(
    queries: list[str],
    *,
    prefer_google: bool = True,
) -> tuple[float, float, str, str] | None:
    """
    Try queries in order. Returns (lat, lon, matched_query, provider) or None.

    Uses GOOGLE_MAPS_API_KEY from env/.env when present; else Nominatim.
    """
    api_key = get_google_maps_api_key() if prefer_google else None
    provider = "google" if api_key else "nominatim"
    geolocator = None
    if not api_key:
        ctx = ssl.create_default_context(cafile=certifi.where())
        geolocator = Nominatim(user_agent="hh-telecom-gis-control-points-v1", ssl_context=ctx)

    for query in queries:
        if api_key:
            result = geocode_google(query, api_key)
            time.sleep(0.15)
        else:
            result = geocode_nominatim(query, geolocator)
        if result:
            lat, lon = result
            return lat, lon, query, provider
    return None


def geocode_provider_label() -> str:
    return "Google Geocoding API" if get_google_maps_api_key() else "Nominatim"
