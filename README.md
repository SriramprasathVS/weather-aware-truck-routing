# Weather-Aware Truck Routing

## Live Links
- **Live App (Frontend - Vercel):** https://weather-aware-truck-routing-hazel-nine.vercel.app
- **API Backend (Django - Render):** https://weather-aware-truck-routing-3xzy.onrender.com
- **Health Check:** https://weather-aware-truck-routing-3xzy.onrender.com/api/health/
- **GitHub Repository:** https://github.com/SriramprasathVS/weather-aware-truck-routing

> *Note:* The backend runs on Render's free tier and may take ~1 minute to wake up after 15 minutes of inactivity.

Full-stack web application built with **React (Vite, JavaScript) + Leaflet** and **Django (Django REST Framework)** that compares **3 distinct driving corridors** between any two locations, scores checkpoint-level weather & truck load-weight risks, recommends the safest route, and visualizes a **0–48 hour corridor weather heatmap**.

## Architecture & Key Decisions
- **Stateless Backend**: No custom database models, migrations, auth, Celery, or Docker. All routing and forecast evaluation happens per request via OSRM and Open-Meteo.
- **Coordinate Safety**: OSRM returns `[lng, lat]`; `backend/routing/services.py` converts all route polylines and checkpoints to `[lat, lng]` before returning JSON to Leaflet.
- **3-Route Guarantee**: Queries OSRM with `alternatives=true`; if fewer than 3 distinct routes are returned, generates perpendicular waypoint queries (~12% / ~22% of corridor span) and deduplicates similar routes. Falls back to deterministic curved corridors only if OSRM is unreachable.
- **Batched Open-Meteo Weather**: Queries `https://api.open-meteo.com/v1/forecast` in batches of max 50 coordinates (`wind_speed_10m` in mph, `rain` and `snowfall` normalized to inches/hr, converting `cm` snowfall via `/ 2.54`). Falls back to a deterministic seeded weather generator (`data_source.weather: "fallback"`) if Open-Meteo fails or departure is outside forecast range.

## Risk Classification & Load Rules (`backend/routing/risk_engine.py`)
Numeric scale: `Low = 1`, `Moderate = 2`, `High = 3`, `Severe = 4`, `No Travel = 5`.

| Hazard | Low (1) | Moderate (2) | High (3) | Severe (4) | No Travel (5) |
| --- | --- | --- | --- | --- | --- |
| Wind (mph) | `< 25` | `25 <= w < 35` | `35 <= w < 45` | `45 <= w < 55` | `>= 55` |
| Rain (in/hr) | `< 0.10` | `0.10 <= r <= 0.25` | `0.25 < r <= 0.50` | `0.50 < r <= 1.00` | `> 1.00` |
| Snow (in/hr) | `< 0.5` | `0.5 <= s <= 1.0` | `1.0 < s <= 2.0` | `2.0 < s <= 3.0` | `> 3.0` |

**Load-Weight Rules** (applied after base weather risk; can only upgrade severity, never downgrade):
- `wind >= 55 mph` → `No Travel` (any load)
- `45 <= wind < 55 mph` and `load_weight_lbs > 30,000` → `No Travel`
- `35 <= wind < 45 mph` and `load_weight_lbs > 40,000` → `Severe`

## Route Recommendation Priority
Routes are sorted ascending by:
```text
(no_travel_miles, severe_miles, high_miles, avg_risk_score, duration_minutes)
```
> **Safety Note**: `no_travel_miles` is placed **ahead** of the 4 standard criteria (Severe miles, High miles, average risk score, and travel duration) so that a route with any `No Travel` closure/wind-rollover miles is never recommended over a passable route. If all 3 routes still have `no_travel_miles > 0`, the UI displays a prominent **"WARNING: No Travel conditions present"** banner.

## Local Setup (Windows PowerShell)

### 1. Backend (Django + DRF)
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py test
python manage.py runserver
```
Backend runs at `http://127.0.0.1:8000`.

### 2. Frontend (React + Vite)
```powershell
cd frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```
Frontend runs at `http://localhost:5173` (and proxies `/api` to `http://127.0.0.1:8000` during dev).

## API Contract
- `GET /api/health/` → `{"status": "ok"}`
- `POST /api/analyze/`
  - Request:
    ```json
    {
      "origin": { "name": "Denver, CO", "lat": 39.7392, "lng": -104.9903 },
      "destination": { "name": "Chicago, IL", "lat": 41.8781, "lng": -87.6298 },
      "departure_time": "2026-12-18T10:00:00Z",
      "load_weight_lbs": 35000,
      "interval_miles": 25
    }
    ```
  - Returns `data_source`, `recommended_route_id`, `has_no_travel_warning`, `routes` (3 ranked routes with `[lat, lng]` `geometry`, `metrics`, and `checkpoints`), and `heatmap_hours` (`hour_offset` `0..48` with `[lat, lng, intensity]` points).

