export interface MapPoint {
  id: string;
  lat: number;
  lng: number;
  title?: string;
  equipment?: string | null;
  subtype?: string | null;
  label?: string | null;
  page?: number | null;
  value?: number | null;
  color?: string | null;
  source?: string;
  imageUrl?: string | null;
  cropFilename?: string | null;
}

export interface MapPointsResponse {
  count: number;
  center: { lat: number; lng: number } | null;
  points: MapPoint[];
}

export interface AppConfig {
  googleMapsApiKey: string;
  apiBaseUrl: string;
  hasMapsKey: boolean;
}
