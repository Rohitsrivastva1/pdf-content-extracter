# Angular + FastAPI Google Maps viewer

## Architecture

```
Angular (web/)  --HTTP-->  FastAPI (api/)  -->  equipment_report.json
     |                          |
     |                    GOOGLE_MAPS_API_KEY (.env)
     v
Google Maps JS (markers from lat/lng JSON)
```

- **GET `/api/map/points`** — equipment lat/lng from the pipeline report  
- **POST `/api/map/points`** — send your own `{lat,lng}` JSON; API returns normalized points for the map  
- **GET `/api/config`** — Maps JS API key from `.env` (change after rollout without rebuilding Angular)  
- **GET `/api/map/control-points`** — georef anchors  

## Setup

1. Root `.env` (gitignored):

```bash
GOOGLE_MAPS_API_KEY=your_key_here
```

Enable **Maps JavaScript API** (+ Geocoding if you use the PDF pipeline) in Google Cloud.

2. Backend:

```bash
pip install -r api/requirements.txt
# from repo root:
uvicorn api.main:app --reload --port 8000
```

3. Frontend:

```bash
cd web
npm install
npm start
```

Open http://localhost:4200

## Example POST body

```json
{
  "points": [
    { "id": "a", "lat": 43.7039, "lng": -79.2527, "title": "Kingston × Cliffside" }
  ]
}
```

Or paste a JSON **array** in the sidebar and click **Send & show on map**.
