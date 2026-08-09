import {
  Component,
  ElementRef,
  OnDestroy,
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
import { JobStatus, MapLinePath, MapPoint } from '../../models/map-point';

@Component({
  selector: 'app-map-view',
  standalone: true,
  imports: [CommonModule, FormsModule, GoogleMap, MapMarker, MapInfoWindow],
  templateUrl: './map-view.component.html',
  styleUrl: './map-view.component.css',
})
export class MapViewComponent implements OnInit, OnDestroy {
  private readonly api = inject(MapApiService);
  private pollTimer: ReturnType<typeof setInterval> | null = null;

  @ViewChild(GoogleMap) googleMap?: GoogleMap;
  @ViewChild('fileInput') fileInput?: ElementRef<HTMLInputElement>;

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
  /** Flag-based cable/plan line overlay (off by default). */
  readonly showLines = signal(false);
  readonly linesBusy = signal(false);
  readonly lineCount = signal(0);
  readonly equipmentFilter = signal<string>('ALL');
  readonly jsonOpen = signal(false);

  private mapRef: google.maps.Map | null = null;
  private lineOverlays: google.maps.Polyline[] = [];
  private cachedLinePaths: MapLinePath[] = [];
  private lineStyle: { color?: string; weight?: number; opacity?: number } = {
    color: '#1a1a1a',
    weight: 2.5,
    opacity: 0.75,
  };

  readonly jobs = signal<JobStatus[]>([]);
  readonly selectedJobId = signal<string>('');
  readonly activeJob = signal<JobStatus | null>(null);
  readonly uploading = signal(false);
  readonly jobBusy = signal(false);
  readonly actionBusy = signal(false);

  clientJson = `[
  { "id": "demo-1", "lat": 43.7039, "lng": -79.2527, "title": "Demo Kingston × Cliffside" }
]`;

  readonly selectedJobCompleted = computed(() => {
    const id = this.selectedJobId();
    if (!id) {
      return false;
    }
    const fromList = this.jobs().find((j) => j.id === id);
    const active = this.activeJob();
    const st = active?.id === id ? active : fromList;
    return st?.state === 'completed';
  });

  readonly progressPercent = computed(() => {
    const j = this.activeJob();
    if (!j) {
      return 0;
    }
    return Math.max(0, Math.min(100, Number(j.percent) || 0));
  });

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
      await this.refreshJobList();
      this.mapsReady.set(true);
    } catch (e: unknown) {
      this.error.set(this.describeError(e));
    } finally {
      this.loading.set(false);
    }
  }

  ngOnDestroy(): void {
    this.stopPolling();
    this.clearLineOverlays();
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
    this.mapRef = map;
    this.lockNorth(map);
    map.addListener('heading_changed', () => this.lockNorth(map));
    map.addListener('tilt_changed', () => this.lockNorth(map));
    if (this.showLines()) {
      this.applyLineOverlays(true);
    }
  }

  async onShowLinesChange(on: boolean): Promise<void> {
    this.showLines.set(on);
    if (!on) {
      this.applyLineOverlays(false);
      return;
    }
    const id = this.selectedJobId();
    if (!id || !this.selectedJobCompleted()) {
      this.error.set('Select a completed job before drawing lines.');
      this.showLines.set(false);
      return;
    }
    if (!this.cachedLinePaths.length) {
      await this.loadJobLines(id);
    }
    this.applyLineOverlays(true);
  }

  private async loadJobLines(jobId: string): Promise<void> {
    this.linesBusy.set(true);
    this.error.set(null);
    try {
      const res = await firstValueFrom(
        this.api.jobMapLines(jobId, { drawLines: true, page: 1 })
      );
      this.cachedLinePaths = res.lines || [];
      this.lineCount.set(res.count || this.cachedLinePaths.length);
      if (res.style) {
        this.lineStyle = { ...this.lineStyle, ...res.style };
      }
    } catch (err: unknown) {
      this.showLines.set(false);
      this.error.set(
        (err as { error?: { detail?: string } })?.error?.detail || 'Load lines failed'
      );
    } finally {
      this.linesBusy.set(false);
    }
  }

  private applyLineOverlays(visible: boolean): void {
    const map = this.mapRef;
    this.clearLineOverlays();
    if (!visible || !map || !this.cachedLinePaths.length) {
      return;
    }
    for (const line of this.cachedLinePaths) {
      this.lineOverlays.push(
        new google.maps.Polyline({
          map,
          path: line.path,
          geodesic: true,
          strokeColor: this.lineStyle.color || '#1a1a1a',
          strokeOpacity: this.lineStyle.opacity ?? 0.75,
          strokeWeight: this.lineStyle.weight ?? 2.5,
          clickable: false,
          zIndex: 1,
        })
      );
    }
  }

  private clearLineOverlays(): void {
    for (const pl of this.lineOverlays) {
      pl.setMap(null);
    }
    this.lineOverlays = [];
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

  triggerUpload(): void {
    this.fileInput?.nativeElement?.click();
  }

  async onFileSelected(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = '';
    if (!file) {
      return;
    }
    if (!file.name.toLowerCase().endsWith('.pdf')) {
      this.error.set('Please upload a PDF file.');
      return;
    }
    this.error.set(null);
    this.uploading.set(true);
    this.jobBusy.set(true);
    try {
      const res = await firstValueFrom(this.api.uploadJob(file));
      this.selectedJobId.set(res.id);
      this.activeJob.set({
        id: res.id,
        filename: res.filename,
        state: res.state,
        percent: 0,
        message: res.message || 'Queued…',
      });
      await this.refreshJobList();
      this.startPolling(res.id);
    } catch (err: unknown) {
      this.jobBusy.set(false);
      this.error.set(
        (err as { error?: { detail?: string } })?.error?.detail || 'Upload failed'
      );
    } finally {
      this.uploading.set(false);
    }
  }

  async refreshJobList(): Promise<void> {
    try {
      const res = await firstValueFrom(this.api.listJobs());
      this.jobs.set(res.jobs || []);
    } catch {
      /* ignore list errors when API starting */
    }
  }

  onJobSelect(jobId: string): void {
    this.selectedJobId.set(jobId);
    const job = this.jobs().find((j) => j.id === jobId) || null;
    this.activeJob.set(job);
    if (job && (job.state === 'queued' || job.state === 'running')) {
      this.jobBusy.set(true);
      this.startPolling(jobId);
    } else {
      this.stopPolling();
      this.jobBusy.set(false);
    }
  }

  private startPolling(jobId: string): void {
    this.stopPolling();
    const tick = async () => {
      try {
        const st = await firstValueFrom(this.api.jobStatus(jobId));
        this.activeJob.set(st);
        if (st.state === 'completed' || st.state === 'failed') {
          this.jobBusy.set(false);
          this.stopPolling();
          await this.refreshJobList();
          if (st.state === 'failed') {
            this.error.set(st.error || 'Job failed');
          } else {
            this.error.set(null);
            this.selectedJobId.set(st.id);
          }
        }
      } catch (err: unknown) {
        this.error.set(
          (err as { error?: { detail?: string } })?.error?.detail || 'Status poll failed'
        );
      }
    };
    void tick();
    this.pollTimer = setInterval(() => void tick(), 1500);
  }

  private stopPolling(): void {
    if (this.pollTimer) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  async exportExcel(): Promise<void> {
    const id = this.selectedJobId();
    if (!id || !this.selectedJobCompleted()) {
      return;
    }
    this.actionBusy.set(true);
    this.error.set(null);
    try {
      const blob = await firstValueFrom(this.api.downloadExcel(id));
      const job = this.jobs().find((j) => j.id === id);
      const name = `${(job?.filename || 'job').replace(/\.pdf$/i, '')}_equipment.xlsx`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = name;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err: unknown) {
      this.error.set(
        (err as { error?: { detail?: string } })?.error?.detail || 'Excel export failed'
      );
    } finally {
      this.actionBusy.set(false);
    }
  }

  async populateMap(): Promise<void> {
    const id = this.selectedJobId();
    if (!id || !this.selectedJobCompleted()) {
      return;
    }
    this.actionBusy.set(true);
    this.error.set(null);
    try {
      const res = await firstValueFrom(this.api.jobMapPoints(id));
      this.equipmentPoints.set(res.points);
      this.cachedLinePaths = [];
      this.lineCount.set(0);
      this.clearLineOverlays();
      if (this.showLines()) {
        await this.loadJobLines(id);
        this.applyLineOverlays(true);
      }
      if (res.center) {
        this.center = res.center;
        this.zoom = 16;
      }
      try {
        const cp = await firstValueFrom(this.api.jobControlPoints(id));
        this.controlPoints.set(cp.points);
      } catch {
        this.controlPoints.set([]);
      }
      this.selected.set(null);
    } catch (err: unknown) {
      this.error.set(
        (err as { error?: { detail?: string } })?.error?.detail || 'Populate map failed'
      );
    } finally {
      this.actionBusy.set(false);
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

  jobLabel(j: JobStatus): string {
    const st = j.state || '?';
    return `${j.id} · ${j.filename || 'pdf'} · ${st}`;
  }
}
