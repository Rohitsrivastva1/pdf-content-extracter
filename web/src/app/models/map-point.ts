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

export interface MapLinePath {
  path: Array<{ lat: number; lng: number }>;
  page?: number | null;
  length_pt?: number | null;
}

export interface MapLinesResponse {
  count: number;
  draw_lines: boolean;
  lines: MapLinePath[];
  style?: {
    color?: string;
    weight?: number;
    opacity?: number;
  };
}

export interface AppConfig {
  googleMapsApiKey: string;
  apiBaseUrl: string;
  hasMapsKey: boolean;
}

export interface JobBranchStatus {
  state?: string;
  percent?: number;
  message?: string;
}

export interface JobStatus {
  id: string;
  filename: string;
  state: 'queued' | 'running' | 'completed' | 'failed' | string;
  percent: number;
  step?: string;
  steps_done?: string[];
  steps_total?: number;
  message?: string;
  branches?: {
    extract?: JobBranchStatus;
    anchors?: JobBranchStatus;
  };
  error?: string | null;
  created_at?: string;
  updated_at?: string;
  stats?: Record<string, number | string>;
}

export interface JobListResponse {
  count: number;
  jobs: JobStatus[];
}

export interface JobUploadResponse {
  id: string;
  state: string;
  filename: string;
  message?: string;
}
