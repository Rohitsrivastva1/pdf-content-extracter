import {
  Component,
  OnInit,
  inject,
  signal,
  computed,
  ViewChild,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { GoogleMap, MapMarker, MapInfoWindow } from '@angular/google-maps';
import { firstValueFrom } from 'rxjs';
import { MapApiService } from '../../services/map-api.service';
import { MapPoint } from '../../models/map-point';

@Component({
  selector: 'app-map-view',
  standalone: true,
  imports: [CommonModule, FormsModule, GoogleMap, MapMarker, MapInfoWindow],
  templateUrl: './map-view.component.html',
  styleUrl: './map-view.component.css',
})
export class MapViewComponent implements OnInit {
  private readonly api = inject(MapApiService);

  @ViewChild(GoogleMap) googleMap?: GoogleMap;

  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly mapsReady = signal(false);
  readonly equipmentPoints = signal<MapPoint[]>([]);
  readonly clientPoints = signal<MapPoint[]>([]);
  readonly controlPoints = signal<MapPoint[]>([]);
  readonly selected = signal<MapPoint | null>(null);
  readonly showControl = signal(false);
  readonly showEquipment = signal(true);
  readonly showClient = signal(true);
  readonly equipmentFilter = signal<string>('ALL');
  readonly jsonOpen = signal(false);

  clientJson = `[
  { "id": "demo-1", "lat": 43.7039, "lng": -79.2527, "title": "Demo Kingston × Cliffside" }
]`;

  readonly equipmentTypes = computed(() => {
    const set = new Set<string>();
    for (const p of this.equipmentPoints()) {
      if (p.equipment) {
        set.add(p.equipment);
      }
    }
    return ['ALL', ...Array.from(set).sort()];
  });

  readonly filteredEquipment = computed(() => {
    const filter = this.equipmentFilter();
    if (filter === 'ALL') {
      return this.equipmentPoints();
    }
    return this.equipmentPoints().filter((p) => p.equipment === filter);
  });

  readonly allVisible = computed(() => {
    const pts: MapPoint[] = [];
    if (this.showEquipment()) {
      pts.push(...this.filteredEquipment());
    }
    if (this.showClient()) {
      pts.push(...this.clientPoints());
    }
    if (this.showControl()) {
      pts.push(...this.controlPoints());
    }
    return pts;
  });

  readonly withImages = computed(
    () => this.filteredEquipment().filter((p) => !!p.imageUrl).length
  );

  center: google.maps.LatLngLiteral = { lat: 43.704, lng: -79.252 };
  zoom = 16;

  /** Always north-up: no rotate / tilt. */
  readonly mapOptions: google.maps.MapOptions = {
    mapTypeControl: true,
    streetViewControl: false,
    fullscreenControl: true,
    rotateControl: false,
    tilt: 0,
    heading: 0,
    gestureHandling: 'greedy',
    clickableIcons: false,
    styles: [
      { featureType: 'poi', stylers: [{ visibility: 'off' }] },
      { featureType: 'transit', stylers: [{ visibility: 'simplified' }] },
    ],
  };

  async ngOnInit(): Promise<void> {
    try {
      const cfg = await firstValueFrom(this.api.getConfig());
      if (!cfg.googleMapsApiKey) {
        this.error.set(
          'GOOGLE_MAPS_API_KEY missing in API .env. Enable Maps JavaScript API in Google Cloud.'
        );
        return;
      }
      await this.api.loadGoogleMaps(cfg.googleMapsApiKey);
      await this.refreshFromApi();
      this.mapsReady.set(true);
    } catch (e: unknown) {
      this.error.set(this.describeError(e));
    } finally {
      this.loading.set(false);
    }
  }

  private describeError(e: unknown): string {
    const http = e as { status?: number; statusText?: string; message?: string; name?: string };
    if (http?.status === 0 || http?.name === 'HttpErrorResponse') {
      return (
        'Cannot reach FastAPI at :8000 (via proxy). ' +
        'In a terminal run: python3 -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir api'
      );
    }
    if (e instanceof Error && e.message) {
      return e.message;
    }
    if (typeof http?.message === 'string' && http.message) {
      return http.message;
    }
    return 'Failed to start map app.';
  }

  onMapReady(map: google.maps.Map): void {
    this.lockNorth(map);
    map.addListener('heading_changed', () => this.lockNorth(map));
    map.addListener('tilt_changed', () => this.lockNorth(map));
  }

  private lockNorth(map: google.maps.Map): void {
    try {
      if (typeof map.getHeading === 'function' && map.getHeading() !== 0) {
        map.setHeading(0);
      }
      if (typeof map.getTilt === 'function' && map.getTilt() !== 0) {
        map.setTilt(0);
      }
    } catch {
      /* raster basemap may not support heading */
    }
  }

  async refreshFromApi(): Promise<void> {
    try {
      const res = await firstValueFrom(this.api.getEquipmentPoints());
      this.equipmentPoints.set(res.points);
      if (res.center) {
        this.center = res.center;
      }
      try {
        const cp = await firstValueFrom(this.api.getControlPoints());
        this.controlPoints.set(cp.points);
      } catch {
        /* optional */
      }
    } catch (err: unknown) {
      const detail =
        (err as { error?: { detail?: string } })?.error?.detail ||
        'Failed to load /api/map/points';
      this.error.set(detail);
    }
  }

  sendClientJson(): void {
    this.error.set(null);
    let parsed: MapPoint[];
    try {
      parsed = JSON.parse(this.clientJson) as MapPoint[];
      if (!Array.isArray(parsed)) {
        throw new Error('JSON must be an array of points');
      }
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : 'Invalid JSON');
      return;
    }

    this.api.postClientPoints(parsed).subscribe({
      next: (res) => {
        this.clientPoints.set(res.points);
        if (res.center) {
          this.center = res.center;
        }
      },
      error: (err) => {
        this.error.set(err?.error?.detail || 'POST /api/map/points failed');
      },
    });
  }

  markerOptions(p: MapPoint): google.maps.MarkerOptions {
    const opts: google.maps.MarkerOptions = {
      title: p.title || p.id,
    };
    const symbolPath = google?.maps?.SymbolPath;
    if (p.color && symbolPath) {
      opts.icon = {
        path: symbolPath.CIRCLE,
        scale: p.source === 'control_points' ? 7 : 6,
        fillColor: p.color,
        fillOpacity: 0.95,
        strokeColor: '#ffffff',
        strokeWeight: 1.5,
      };
    }
    return opts;
  }

  onMarkerClick(p: MapPoint, info: MapInfoWindow, marker: MapMarker): void {
    this.selected.set(p);
    info.open(marker);
  }

  selectPoint(p: MapPoint): void {
    this.selected.set(p);
    this.center = { lat: p.lat, lng: p.lng };
    this.zoom = Math.max(this.zoom, 18);
  }

  clearSelection(): void {
    this.selected.set(null);
  }
}
