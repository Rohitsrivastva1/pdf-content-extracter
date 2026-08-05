# HH Angular map UI

Google Maps front end for the FastAPI job pipeline.

## Run

From repo root (preferred):

```bash
./scripts/start-map-ui.sh
```

Or:

```bash
# Terminal 1 — API
cd ..
python3 -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir api

# Terminal 2 — this app
npm start -- --host 127.0.0.1 --port 4200
```

Open **http://127.0.0.1:4200**.

Requires `GOOGLE_MAPS_API_KEY` in the **repo root** `.env` (Maps JavaScript API enabled).

`proxy.conf.json` forwards `/api` and `/media` to `:8000`.

## Docs

See [`../docs/`](../docs/) for architecture, flows, and full how-to.
