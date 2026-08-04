import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { importLibrary, setOptions } from '@googlemaps/js-api-loader';
import { AppConfig, MapPoint, MapPointsResponse } from '../models/map-point';
import { environment } from '../../environments/environment';

@Injectable({ providedIn: 'root' })
export class MapApiService {
  private readonly http = inject(HttpClient);
  private readonly baseUrl = environment.apiBaseUrl;
  private mapsLoadPromise: Promise<void> | null = null;

  getConfig(): Observable<AppConfig> {
    return this.http.get<AppConfig>(`${this.baseUrl}/api/config`);
  }

  getEquipmentPoints(params?: { equipment?: string; page?: number }): Observable<MapPointsResponse> {
    const query: string[] = [];
    if (params?.equipment) {
      query.push(`equipment=${encodeURIComponent(params.equipment)}`);
    }
    if (params?.page != null) {
      query.push(`page=${params.page}`);
    }
    const qs = query.length ? `?${query.join('&')}` : '';
    return this.http.get<MapPointsResponse>(`${this.baseUrl}/api/map/points${qs}`);
  }

  getControlPoints(): Observable<MapPointsResponse> {
    return this.http.get<MapPointsResponse>(`${this.baseUrl}/api/map/control-points`);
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
