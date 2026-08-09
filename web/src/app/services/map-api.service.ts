import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { importLibrary, setOptions } from '@googlemaps/js-api-loader';
import {
  AppConfig,
  JobListResponse,
  JobStatus,
  JobUploadResponse,
  MapLinesResponse,
  MapPoint,
  MapPointsResponse,
} from '../models/map-point';
import { environment } from '../../environments/environment';

@Injectable({ providedIn: 'root' })
export class MapApiService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = environment.apiBaseUrl;
  private mapsLoadPromise: Promise<void> | null = null;

  getConfig(): Observable<AppConfig> {
    return this.http.post<AppConfig>(`${this.baseUrl}/api/config`, {});
  }

  health(): Observable<{ status: string }> {
    return this.http.post<{ status: string }>(`${this.baseUrl}/api/health`, {});
  }

  uploadJob(file: File): Observable<JobUploadResponse> {
    const form = new FormData();
    form.append('file', file, file.name);
    return this.http.post<JobUploadResponse>(`${this.baseUrl}/api/jobs/upload`, form);
  }

  listJobs(): Observable<JobListResponse> {
    return this.http.post<JobListResponse>(`${this.baseUrl}/api/jobs/list`, {});
  }

  jobStatus(jobId: string): Observable<JobStatus> {
    return this.http.post<JobStatus>(`${this.baseUrl}/api/jobs/status`, { job_id: jobId });
  }

  downloadExcel(jobId: string): Observable<Blob> {
    return this.http.post(`${this.baseUrl}/api/jobs/excel`, { job_id: jobId }, {
      responseType: 'blob',
    });
  }

  jobMapPoints(jobId: string, params?: { equipment?: string; page?: number }): Observable<MapPointsResponse> {
    return this.http.post<MapPointsResponse>(`${this.baseUrl}/api/jobs/map/points`, {
      job_id: jobId,
      equipment: params?.equipment,
      page: params?.page,
    });
  }

  jobControlPoints(jobId: string): Observable<MapPointsResponse> {
    return this.http.post<MapPointsResponse>(`${this.baseUrl}/api/jobs/map/control-points`, {
      job_id: jobId,
    });
  }

  /** Flag-based: only fetches/draws when draw_lines is true. */
  jobMapLines(
    jobId: string,
    opts?: { drawLines?: boolean; page?: number; force?: boolean }
  ): Observable<MapLinesResponse> {
    return this.http.post<MapLinesResponse>(`${this.baseUrl}/api/jobs/map/lines`, {
      job_id: jobId,
      draw_lines: opts?.drawLines ?? true,
      page: opts?.page ?? 1,
      force: opts?.force ?? false,
    });
  }

  /** Send custom lat/lng JSON; API normalizes and returns points for the map. */
  postClientPoints(points: MapPoint[]): Observable<MapPointsResponse> {
    return this.http.post<MapPointsResponse>(`${this.baseUrl}/api/map/points`, { points });
  }

  /**
   * Bootstrap Maps via official loader so `google.maps.importLibrary` exists
   * (required by @angular/google-maps v19+).
   */
  loadGoogleMaps(apiKey: string): Promise<void> {
    if (this.mapsLoadPromise) {
      return this.mapsLoadPromise;
    }

    this.mapsLoadPromise = (async () => {
      setOptions({
        key: apiKey,
        v: 'weekly',
      });

      try {
        await importLibrary('maps');
      } catch (err) {
        this.mapsLoadPromise = null;
        const detail = err instanceof Error ? err.message : String(err);
        throw new Error(
          `Google Maps failed to load (${detail}). ` +
            'Enable Maps JavaScript API on this key and allow http://localhost:4200/*.'
        );
      }

      if (typeof google?.maps?.importLibrary !== 'function') {
        this.mapsLoadPromise = null;
        throw new Error(
          'google.maps.importLibrary missing after load — Maps JavaScript API may be blocked on this key.'
        );
      }
    })();

    return this.mapsLoadPromise;
  }
}
