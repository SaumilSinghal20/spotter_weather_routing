# Spotter — Weather-Aware Truck Routing

React + Django app that helps a truck driver pick the safest of **3 routes**
based on weather at each checkpoint's **estimated arrival time**, load weight,
and travel time.

## What it does

- Enter origin, destination, departure date/time, load weight (lb), and a
  weather sampling interval (every **10 / 25 / 50 miles**).
- Generates 3 route options and samples forecast weather at each checkpoint
  at the truck's ETA there — not at departure time.
- Classifies each checkpoint Low / Moderate / High / Severe / No Travel using
  the brief's wind, rain, and snow thresholds, then applies the load rules:
  - ≥55 mph → No Travel for any load
  - 45–54 mph + load >30,000 lb → No Travel
  - 35–44 mph + load >40,000 lb → Severe
- Recommends a route by fewest No-Travel miles, then fewest Severe miles,
  fewest High miles, lowest average risk, then shortest travel time.
- Shows all routes, checkpoints (click for ETA + weather + why), ETAs, and
  route summaries on a Leaflet map.
- Shows a weather-risk **heatmap along the trip corridor** with a
  **0–48 hour slider** (plus play/pause animation).

## Architecture

```
React (Vite) ──POST /api/plan──▶ Django
                                   ├─ Nominatim   geocoding
                                   ├─ OSRM        routing (3 alternatives)
                                   └─ Open-Meteo  hourly weather forecast
```

All three APIs are free and need no keys, so the hosted demo works with no
secrets. Django serves the built React app in production (single service).

Key files:

- `backend/routing/risk.py` — pure risk/load rules + recommendation ranking,
  unit-tested at every threshold boundary.
- `backend/routing/services.py` — geocoding, routing, checkpoint sampling,
  weather fetching, heatmap corridor, plan assembly.
- `backend/routing/views.py` — `POST /api/plan` validation + JSON response.
- `frontend/src/App.jsx` — form, map, heatmap slider, route cards,
  checkpoint table.

### Design decisions worth knowing

- **ETA-based weather:** checkpoint ETA assumes steady progress
  (time ∝ distance covered). Weather is the nearest forecast hour to that ETA.
- **Always 3 distinct routes:** OSRM often returns only 1–2 alternatives on
  long hauls, so fallback routes are generated via offset waypoints either
  side of the corridor and kept only if their midpoint is >25 mi from routes
  already chosen.
- **Segment miles:** each checkpoint represents the miles around it
  (half-interval at the ends), so Severe/High/No-Travel miles sum to the
  route distance and routes sampled at the same interval compare fairly.
- **No-Travel ranks first:** the brief's ranking starts at Severe miles;
  No-Travel is placed ahead of it because a route that must not be driven
  should never beat one that can.
- **Performance:** weather points are deduped to ~1 km grid cells and fetched
  in parallel chunks (Open-Meteo accepts many locations per call); route
  geometry is downsampled to ~800 points for display while checkpoints are
  sampled from the full geometry.

## Run locally

Backend (terminal 1):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

Frontend (terminal 2):

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173, proxies /api to Django
```

Tests:

```bash
cd backend && python manage.py test routing
```

## Deploy (single Docker service)

```bash
docker build -t spotter-routing .
docker run -p 8000:8000 -e PORT=8000 spotter-routing
```

The same Dockerfile deploys as-is on Render / Railway / Fly.io
(set `DJANGO_SECRET_KEY` and `ALLOWED_HOSTS` in the environment).

## Limitations / next steps

- OSRM's public router is car-profile; a production version would use a
  truck profile (height/weight/hazmat restrictions).
- ETA assumes constant average speed; traffic and rest stops are not modelled.
- Weather is a forecast model (Open-Meteo), nearest-hour resolution.
- Results are not cached; repeated identical plans re-fetch upstream data.
