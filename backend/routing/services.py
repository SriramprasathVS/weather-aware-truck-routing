"""External routing (OSRM) and weather (Open-Meteo) integration services."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import hashlib
import math
import threading
import time
import requests
from requests.adapters import HTTPAdapter

from .risk_engine import compute_route_metrics, evaluate_checkpoint_risk, rank_routes

OSRM_BASE_URL = "https://router.project-osrm.org/route/v1/driving"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

METERS_TO_MILES = 0.000621371
EARTH_RADIUS_MILES = 3958.7613
WEATHER_BATCH_SIZE = 50
CORRIDOR_MAX_POINTS_PER_ROUTE = 22
HTTP_TIMEOUT = (2.5, 4.5)
ROUTE_CACHE_TTL_SEC = 15 * 60
WEATHER_CACHE_TTL_SEC = 5 * 60

_ORIG_REQUESTS_GET = requests.get
_THREAD_LOCAL = threading.local()
_CACHE_LOCK = threading.Lock()
_ROUTE_CACHE: dict[tuple[float, float, float, float], tuple[float, list[dict]]] = {}
_WEATHER_CACHE: dict[
    tuple[float, float, str, str], tuple[float, dict[datetime, tuple[float, float, float]]]
] = {}


def _is_mocked_requests() -> bool:
    """Return True when tests patch routing.services.requests.get."""
    return requests.get is not _ORIG_REQUESTS_GET


def _get_http_session() -> requests.Session:
    """Return a thread-local keep-alive Session with connection pooling."""
    session = getattr(_THREAD_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _THREAD_LOCAL.session = session
    return session


def _http_get(url: str, params: dict | None = None, timeout=HTTP_TIMEOUT) -> requests.Response:
    """Execute HTTP GET using keep-alive session (or patched requests.get in tests)."""
    if _is_mocked_requests():
        return requests.get(url, params=params, timeout=timeout)
    return _get_http_session().get(url, params=params, timeout=timeout)


def parse_departure_time(raw_value: str | None) -> datetime:
    """Parse ISO-8601 departure timestamp to timezone-aware UTC datetime."""
    if not raw_value:
        return (datetime.now(timezone.utc) + timedelta(hours=1)).replace(
            minute=0, second=0, microsecond=0
        )
    normalized = raw_value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_iso_utc(dt: datetime) -> str:
    """Format a datetime as ISO-8601 UTC string ending in Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in miles between two [lat, lng] coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_MILES * c


def _osrm_coords_to_latlng(osrm_coords: list[list[float]]) -> list[list[float]]:
    """Convert OSRM [lng, lat] pairs to Leaflet-ready [lat, lng] pairs."""
    return [[round(pt[1], 6), round(pt[0], 6)] for pt in osrm_coords]


def _downsample_geometry(coords: list[list[float]], max_points: int) -> list[list[float]]:
    """Evenly downsample a polyline to at most max_points while keeping endpoints."""
    n = len(coords)
    if n <= max_points or max_points < 2:
        return coords
    indices = [round(i * (n - 1) / (max_points - 1)) for i in range(max_points)]
    # Deduplicate consecutive identical indices while preserving order
    seen = set()
    result = []
    for idx in indices:
        if idx not in seen:
            seen.add(idx)
            result.append(coords[idx])
    return result


def _bearing_turn_degrees(
    p1: list[float], p2: list[float], p3: list[float]
) -> float:
    """Return turn angle in degrees (0=straight, 180=U-turn) at p2."""
    cos_lat = max(0.2, math.cos(math.radians(p2[0])))
    v1x = (p2[1] - p1[1]) * cos_lat
    v1y = p2[0] - p1[0]
    v2x = (p3[1] - p2[1]) * cos_lat
    v2y = p3[0] - p2[0]
    mag1 = math.hypot(v1x, v1y)
    mag2 = math.hypot(v2x, v2y)
    if mag1 == 0.0 or mag2 == 0.0:
        return 0.0
    cos_theta = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (mag1 * mag2)))
    return math.degrees(math.acos(cos_theta))


def _is_valid_route(
    candidate: dict, primary_distance_miles: float | None = None
) -> bool:
    """Reject candidate routes with spurs/U-turns/loops or unreasonable detours."""
    geom = candidate.get("geometry", [])
    if len(geom) < 2:
        return False

    dist = float(candidate.get("distance_miles", 0.0))
    if primary_distance_miles and primary_distance_miles > 0.0:
        if dist > 1.75 * primary_distance_miles:
            return False

    # Build a 1.0-mile-filtered vertex sequence to detect sharp >140 deg reversals / spurs
    filtered = [geom[0]]
    for pt in geom[1:-1]:
        if haversine_miles(filtered[-1][0], filtered[-1][1], pt[0], pt[1]) >= 1.0:
            filtered.append(pt)
    if len(filtered) >= 1 and geom[-1] != filtered[-1]:
        if haversine_miles(filtered[-1][0], filtered[-1][1], geom[-1][0], geom[-1][1]) >= 1.0:
            filtered.append(geom[-1])

    for i in range(1, len(filtered) - 1):
        if _bearing_turn_degrees(filtered[i - 1], filtered[i], filtered[i + 1]) > 140.0:
            return False

    # Loop / backtrack check: revisiting within 12 mi after >25 mi of travel
    sampled = _downsample_geometry(geom, 140)
    cum_miles = [0.0]
    for i in range(len(sampled) - 1):
        cum_miles.append(
            cum_miles[-1]
            + haversine_miles(
                sampled[i][0], sampled[i][1], sampled[i + 1][0], sampled[i + 1][1]
            )
        )

    for i in range(len(sampled)):
        for j in range(i + 1, len(sampled)):
            if cum_miles[j] - cum_miles[i] <= 25.0:
                continue
            if (
                haversine_miles(
                    sampled[i][0], sampled[i][1], sampled[j][0], sampled[j][1]
                )
                < 12.0
            ):
                return False

    return True


def _is_duplicate_route(candidate: dict, existing_routes: list[dict]) -> bool:
    """Return True unless >=20% of downsampled points sit >15 miles from existing routes."""
    cand_samples = _downsample_geometry(candidate["geometry"], 25)
    if not cand_samples:
        return True

    for existing in existing_routes:
        ex_samples = _downsample_geometry(existing["geometry"], 40)
        if not ex_samples:
            return True

        far_points = 0
        for pt in cand_samples:
            min_sep = min(
                haversine_miles(pt[0], pt[1], ex_pt[0], ex_pt[1])
                for ex_pt in ex_samples
            )
            if min_sep > 15.0:
                far_points += 1

        if (far_points / len(cand_samples)) < 0.20:
            return True

    return False


def _query_osrm(
    waypoints: list[tuple[float, float]],
    alternatives: bool | int = False,
    continue_straight: bool = False,
) -> list[dict]:
    """Query OSRM driving endpoint and return normalized route dicts with [lat, lng] geometry."""
    coord_str = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in waypoints)
    if isinstance(alternatives, bool):
        alt_param = "true" if alternatives else "false"
    else:
        alt_param = str(alternatives)

    params = {
        "overview": "full",
        "geometries": "geojson",
        "alternatives": alt_param,
    }
    if continue_straight:
        params["continue_straight"] = "true"

    resp = _http_get(
        f"{OSRM_BASE_URL}/{coord_str}",
        params=params,
        timeout=HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("code") != "Ok" or not payload.get("routes"):
        return []

    parsed = []
    for raw in payload["routes"]:
        raw_coords = raw.get("geometry", {}).get("coordinates", [])
        if len(raw_coords) < 2:
            continue
        legs = raw.get("legs", [])
        summary = ""
        if legs and isinstance(legs[0], dict):
            summary = (legs[0].get("summary") or "").strip()

        parsed.append(
            {
                "distance_miles": round(float(raw["distance"]) * METERS_TO_MILES, 2),
                "duration_minutes": round(float(raw["duration"]) / 60.0, 1),
                "geometry": _osrm_coords_to_latlng(raw_coords),
                "summary": summary,
                "source": "osrm",
            }
        )
    return parsed


def _build_curved_fallback_route(
    origin: dict,
    destination: dict,
    offset_factor: float,
    label: str,
) -> dict:
    """Create a deterministic smooth curved polyline fallback when OSRM is unavailable."""
    lat1, lng1 = float(origin["lat"]), float(origin["lng"])
    lat2, lng2 = float(destination["lat"]), float(destination["lng"])
    dlat = lat2 - lat1
    dlng = lng2 - lng1

    if abs(dlat) < 0.01 and abs(dlng) < 0.01:
        perp_lat, perp_lng = 0.08 * offset_factor, 0.08 * offset_factor
    else:
        perp_lat = -dlng * offset_factor
        perp_lng = dlat * offset_factor

    steps = 36
    geometry = []
    for i in range(steps + 1):
        t = i / steps
        arc = math.sin(math.pi * t)
        lat = max(-85.0, min(85.0, lat1 + dlat * t + perp_lat * arc))
        lng = max(-180.0, min(180.0, lng1 + dlng * t + perp_lng * arc))
        geometry.append([round(lat, 6), round(lng, 6)])

    raw_dist = sum(
        haversine_miles(geometry[i][0], geometry[i][1], geometry[i + 1][0], geometry[i + 1][1])
        for i in range(len(geometry) - 1)
    )
    # Apply realistic road tortuosity factor and ~60 mph truck speed
    road_dist = round(max(raw_dist * 1.12, 0.1), 2)
    duration_min = round((road_dist / 60.0) * 60.0, 1)

    return {
        "distance_miles": road_dist,
        "duration_minutes": duration_min,
        "geometry": geometry,
        "summary": label,
        "source": "fallback",
    }


def fetch_three_routes(origin: dict, destination: dict) -> tuple[list[dict], str]:
    """Fetch 3 distinct, spur-free routes from OSRM with parallel waypoint detours and TTL cache."""
    lat1, lng1 = float(origin["lat"]), float(origin["lng"])
    lat2, lng2 = float(destination["lat"]), float(destination["lng"])
    use_cache = not _is_mocked_requests()
    cache_key = (round(lat1, 3), round(lng1, 3), round(lat2, 3), round(lng2, 3))

    if use_cache:
        now = time.monotonic()
        with _CACHE_LOCK:
            cached = _ROUTE_CACHE.get(cache_key)
            if cached and (now - cached[0]) < ROUTE_CACHE_TTL_SEC:
                return [{**r} for r in cached[1]], "osrm"

    routes: list[dict] = []
    osrm_ok = False
    primary_distance: float | None = None

    try:
        primary_candidates = _query_osrm([(lat1, lng1), (lat2, lng2)], alternatives=3)
        for cand in primary_candidates:
            if not _is_valid_route(cand, primary_distance):
                continue
            if not _is_duplicate_route(cand, routes):
                routes.append(cand)
                osrm_ok = True
                if primary_distance is None:
                    primary_distance = cand["distance_miles"]
            if len(routes) >= 3:
                break
    except requests.RequestException:
        pass

    if len(routes) < 3:
        dlat = lat2 - lat1
        dlng = lng2 - lng1
        cos_mid = max(0.25, math.cos(math.radians((lat1 + lat2) / 2.0)))

        # Perpendicular vector scaled in geographic degrees for balanced lateral offsets
        perp_lat = -dlng * cos_mid
        perp_lng = dlat / cos_mid

        # Cap total waypoint detour candidates at 6, run in parallel batches of 3
        detour_specs = [
            (0.50, 0.20),
            (0.50, -0.20),
            (0.33, 0.20),
            (0.67, -0.20),
            (0.50, 0.35),
            (0.50, -0.35),
        ]

        def _fetch_detour(spec: tuple[float, float]) -> tuple[float, list[dict]]:
            along_t, lateral_factor = spec
            base_lat = lat1 + dlat * along_t
            base_lng = lng1 + dlng * along_t
            if abs(dlat) < 0.02 and abs(dlng) < 0.02:
                wp_lat = max(-85.0, min(85.0, base_lat + 0.15 * lateral_factor))
                wp_lng = max(-180.0, min(180.0, base_lng - 0.15 * lateral_factor))
            else:
                wp_lat = max(-85.0, min(85.0, base_lat + perp_lat * lateral_factor))
                wp_lng = max(-180.0, min(180.0, base_lng + perp_lng * lateral_factor))
            try:
                cands = _query_osrm(
                    [(lat1, lng1), (wp_lat, wp_lng), (lat2, lng2)],
                    alternatives=False,
                    continue_straight=True,
                )
                return lateral_factor, cands
            except requests.RequestException:
                return lateral_factor, []

        for batch_start in range(0, len(detour_specs), 3):
            if len(routes) >= 3:
                break
            batch_specs = detour_specs[batch_start : batch_start + 3]
            with ThreadPoolExecutor(max_workers=3) as pool:
                batch_results = list(pool.map(_fetch_detour, batch_specs))

            for lateral_factor, alt_candidates in batch_results:
                if len(routes) >= 3:
                    break
                for cand in alt_candidates:
                    if not _is_valid_route(cand, primary_distance):
                        continue
                    if not _is_duplicate_route(cand, routes):
                        if not cand["summary"]:
                            direction = "North/West" if lateral_factor > 0 else "South/East"
                            cand["summary"] = f"{direction} Corridor"
                        routes.append(cand)
                        osrm_ok = True
                        if primary_distance is None:
                            primary_distance = cand["distance_miles"]
                        break

    used_fallback = False
    fallback_specs = [
        (0.0, "Direct Corridor (Fallback)"),
        (0.18, "Northern/Western Offset (Fallback)"),
        (-0.18, "Southern/Eastern Offset (Fallback)"),
        (0.30, "Outer Alternate (Fallback)"),
    ]
    for offset_factor, label in fallback_specs:
        if len(routes) >= 3:
            break
        cand = _build_curved_fallback_route(origin, destination, offset_factor, label)
        if not _is_duplicate_route(cand, routes) or not osrm_ok:
            routes.append(cand)
            used_fallback = True

    if osrm_ok and not used_fallback:
        routing_source = "osrm"
    elif osrm_ok and used_fallback:
        routing_source = "osrm+fallback"
    else:
        routing_source = "fallback"

    final_routes = routes[:3]
    if use_cache and routing_source == "osrm":
        with _CACHE_LOCK:
            _ROUTE_CACHE[cache_key] = (time.monotonic(), [{**r} for r in final_routes])

    return final_routes, routing_source


def sample_checkpoints(
    geometry: list[list[float]],
    total_distance_miles: float,
    total_duration_minutes: float,
    departure_dt: datetime,
    interval_miles: float,
) -> list[dict]:
    """Sample checkpoints every interval_miles along geometry using haversine interpolation."""
    if not geometry:
        return []

    if len(geometry) == 1 or total_distance_miles <= 0.0:
        pt = geometry[0]
        return [
            {
                "index": 0,
                "lat": pt[0],
                "lng": pt[1],
                "mile": 0.0,
                "eta": format_iso_utc(departure_dt),
            }
        ]

    seg_lengths = [
        haversine_miles(
            geometry[i][0], geometry[i][1], geometry[i + 1][0], geometry[i + 1][1]
        )
        for i in range(len(geometry) - 1)
    ]
    raw_total = sum(seg_lengths)
    scale = (total_distance_miles / raw_total) if raw_total > 0 else 1.0

    # Build cumulative scaled miles per vertex
    cum_miles = [0.0]
    for seg_len in seg_lengths:
        cum_miles.append(cum_miles[-1] + seg_len * scale)

    checkpoints: list[dict] = []

    def make_cp(idx: int, lat: float, lng: float, mile: float) -> dict:
        fraction = min(1.0, max(0.0, mile / total_distance_miles)) if total_distance_miles > 0 else 0.0
        eta_dt = departure_dt + timedelta(minutes=fraction * total_duration_minutes)
        return {
            "index": idx,
            "lat": round(lat, 6),
            "lng": round(lng, 6),
            "mile": round(mile, 2),
            "eta": format_iso_utc(eta_dt),
        }

    # Start mile 0
    checkpoints.append(make_cp(0, geometry[0][0], geometry[0][1], 0.0))

    target = float(interval_miles)
    seg_idx = 0
    while target < total_distance_miles - 0.25:
        while seg_idx < len(seg_lengths) - 1 and cum_miles[seg_idx + 1] < target:
            seg_idx += 1

        seg_start = cum_miles[seg_idx]
        seg_end = cum_miles[seg_idx + 1]
        span = seg_end - seg_start
        t = ((target - seg_start) / span) if span > 0 else 0.0
        t = max(0.0, min(1.0, t))

        p1 = geometry[seg_idx]
        p2 = geometry[seg_idx + 1]
        lat = p1[0] + (p2[0] - p1[0]) * t
        lng = p1[1] + (p2[1] - p1[1]) * t
        checkpoints.append(make_cp(len(checkpoints), lat, lng, target))
        target += float(interval_miles)

    # End checkpoint
    end_pt = geometry[-1]
    checkpoints.append(
        make_cp(len(checkpoints), end_pt[0], end_pt[1], total_distance_miles)
    )
    return checkpoints


def _coord_key(lat: float, lng: float) -> tuple[float, float]:
    """Spatial deduplication key (~2 decimals, ~0.7 mi) to avoid redundant Open-Meteo calls."""
    return (round(lat, 2), round(lng, 2))


def _parse_open_meteo_entry(entry: dict) -> dict[datetime, tuple[float, float, float]]:
    """Parse one Open-Meteo location payload into {utc_datetime: (wind_mph, rain_in_hr, snow_in_hr)}."""
    hourly = entry.get("hourly", {})
    units = entry.get("hourly_units", {})

    times = hourly.get("time", [])
    winds = hourly.get("wind_speed_10m", [])
    rains = hourly.get("rain", [])
    snows = hourly.get("snowfall", [])

    wind_unit = (units.get("wind_speed_10m") or "mp/h").lower()
    rain_unit = (units.get("rain") or "inch").lower()
    snow_unit = (units.get("snowfall") or "inch").lower()

    series: dict[datetime, tuple[float, float, float]] = {}
    for idx, ts in enumerate(times):
        dt = datetime.fromisoformat(ts).replace(tzinfo=timezone.utc)
        w = float(winds[idx]) if idx < len(winds) and winds[idx] is not None else 0.0
        r = float(rains[idx]) if idx < len(rains) and rains[idx] is not None else 0.0
        s = float(snows[idx]) if idx < len(snows) and snows[idx] is not None else 0.0

        if "km" in wind_unit:
            w *= 0.621371
        elif "m/s" in wind_unit:
            w *= 2.23694

        if rain_unit == "mm":
            r /= 25.4
        elif rain_unit == "cm":
            r /= 2.54

        if snow_unit == "cm":
            s /= 2.54
        elif snow_unit == "mm":
            s /= 25.4

        series[dt] = (round(max(0.0, w), 2), round(max(0.0, r), 3), round(max(0.0, s), 3))
    return series


def _fetch_open_meteo_batch(
    coords: list[tuple[float, float]],
    start_date: str,
    end_date: str,
) -> list[dict[datetime, tuple[float, float, float]]]:
    """Fetch a single <=50-coordinate batch from Open-Meteo Forecast API."""
    params = {
        "latitude": ",".join(f"{lat:.4f}" for lat, _ in coords),
        "longitude": ",".join(f"{lng:.4f}" for _, lng in coords),
        "hourly": "wind_speed_10m,rain,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "UTC",
        "start_date": start_date,
        "end_date": end_date,
    }
    resp = _http_get(OPEN_METEO_FORECAST_URL, params=params, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    entries = payload if isinstance(payload, list) else [payload]
    return [_parse_open_meteo_entry(entry) for entry in entries]


def _generate_seeded_weather_series(
    lat: float,
    lng: float,
    start_dt: datetime,
    end_dt: datetime,
) -> dict[datetime, tuple[float, float, float]]:
    """Deterministic fallback weather generator when Open-Meteo is unavailable or out of range."""
    seed_bytes = hashlib.sha256(f"{lat:.3f},{lng:.3f}".encode("utf-8")).digest()
    phase = (seed_bytes[0] / 255.0) * math.tau
    storm_bias = seed_bytes[1] / 255.0

    start_hour = start_dt.replace(minute=0, second=0, microsecond=0)
    total_hours = max(1, int((end_dt - start_hour).total_seconds() // 3600) + 2)

    series: dict[datetime, tuple[float, float, float]] = {}
    for h in range(total_hours):
        dt = start_hour + timedelta(hours=h)
        wave = math.sin(phase + h * 0.18 + lat * 0.15 + lng * 0.08)
        gust = 0.5 + 0.5 * math.cos(phase * 1.7 + h * 0.25 - lng * 0.1)

        wind = 10.0 + 24.0 * max(0.0, wave) + 18.0 * (storm_bias * gust)
        rain = 0.0
        snow = 0.0
        if wave > 0.35 and storm_bias > 0.45:
            intensity = (wave - 0.35) * storm_bias
            if abs(lat) >= 39.0 and dt.month in (11, 12, 1, 2, 3):
                snow = min(2.4, intensity * 2.2)
            else:
                rain = min(0.85, intensity * 0.75)

        series[dt] = (round(wind, 2), round(rain, 3), round(snow, 3))
    return series


def _generate_demo_storm_series(
    lat: float,
    lng: float,
    start_dt: datetime,
    end_dt: datetime,
) -> dict[datetime, tuple[float, float, float]]:
    """Deterministic demo storm generator spanning calm through Severe/No Travel across 0-48h."""
    start_hour = start_dt.replace(minute=0, second=0, microsecond=0)
    total_hours = max(1, int((end_dt - start_hour).total_seconds() // 3600) + 2)

    series: dict[datetime, tuple[float, float, float]] = {}
    for h in range(total_hours):
        dt = start_hour + timedelta(hours=h)
        # Moving eastward frontal band across longitude + subtle latitude variation
        front_lng = -106.0 + (h * 0.48)
        dist_from_front = abs(lng - front_lng)
        lat_band = math.exp(-((lat - (39.0 + 2.0 * math.sin(h * 0.12))) ** 2) / 36.0)
        storm_core = math.exp(-(dist_from_front ** 2) / 14.0) * (0.45 + 0.55 * lat_band)

        # Secondary high-wind pocket appearing later in the 48h window
        pocket_lng = -93.0 + ((h - 20) * 0.35)
        secondary = math.exp(-((lng - pocket_lng) ** 2) / 10.0) * (0.75 if h >= 14 else 0.25)

        severity = min(1.0, max(storm_core, secondary))
        base_breeze = 7.0 + 12.0 * max(0.0, math.sin(lat * 0.4 + lng * 0.2 + h * 0.2))
        wind = base_breeze + severity * 50.0

        rain = 0.0
        snow = 0.0
        if severity > 0.45:
            precip_intensity = (severity - 0.45) / 0.55
            if lat >= 39.5:
                snow = min(3.4, precip_intensity * 3.3)
            else:
                rain = min(1.15, precip_intensity * 1.1)

        series[dt] = (round(wind, 2), round(rain, 3), round(snow, 3))
    return series


def fetch_weather_map(
    coords: list[tuple[float, float]],
    start_dt: datetime,
    end_dt: datetime,
    use_demo_weather: bool = False,
) -> tuple[dict[tuple[float, float], dict[datetime, tuple[float, float, float]]], str]:
    """Fetch batched Open-Meteo forecasts (or simulated demo storm) with TTL cache and fallback."""
    unique_coords: list[tuple[float, float]] = []
    seen = set()
    for lat, lng in coords:
        key = _coord_key(lat, lng)
        if key not in seen:
            seen.add(key)
            unique_coords.append(key)

    if not unique_coords:
        return {}, "simulated_demo" if use_demo_weather else "open-meteo"

    if use_demo_weather:
        demo_map = {
            coord: _generate_demo_storm_series(coord[0], coord[1], start_dt, end_dt)
            for coord in unique_coords
        }
        return demo_map, "simulated_demo"

    start_date = start_dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    end_date = end_dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    use_cache = not _is_mocked_requests()

    weather_map: dict[tuple[float, float], dict[datetime, tuple[float, float, float]]] = {}
    missing_coords: list[tuple[float, float]] = []

    if use_cache:
        now = time.monotonic()
        with _CACHE_LOCK:
            for coord in unique_coords:
                cached = _WEATHER_CACHE.get((coord[0], coord[1], start_date, end_date))
                if cached and (now - cached[0]) < WEATHER_CACHE_TTL_SEC:
                    weather_map[coord] = cached[1]
                else:
                    missing_coords.append(coord)
    else:
        missing_coords = unique_coords

    if not missing_coords:
        return weather_map, "open-meteo"

    batches = [
        missing_coords[i : i + WEATHER_BATCH_SIZE]
        for i in range(0, len(missing_coords), WEATHER_BATCH_SIZE)
    ]

    try:
        pool = ThreadPoolExecutor(max_workers=min(3, len(batches)))
        try:
            future_to_batch = {
                pool.submit(_fetch_open_meteo_batch, b, start_date, end_date): b
                for b in batches
            }
            new_entries: dict[tuple[float, float], dict[datetime, tuple[float, float, float]]] = {}
            for fut in as_completed(future_to_batch):
                batch = future_to_batch[fut]
                results = fut.result()
                if len(results) != len(batch):
                    raise ValueError("Mismatched batch length from Open-Meteo")
                for coord, series in zip(batch, results):
                    if not series:
                        raise ValueError("Empty hourly forecast returned by Open-Meteo")
                    new_entries[coord] = series
                    weather_map[coord] = series
        except Exception:
            for f in future_to_batch:
                f.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)

        if use_cache and new_entries:
            now = time.monotonic()
            with _CACHE_LOCK:
                for coord, series in new_entries.items():
                    _WEATHER_CACHE[(coord[0], coord[1], start_date, end_date)] = (now, series)

        return weather_map, "open-meteo"
    except Exception:
        for coord in unique_coords:
            weather_map[coord] = _generate_seeded_weather_series(
                coord[0], coord[1], start_dt, end_dt
            )
        return weather_map, "fallback"


def _closest_weather(
    series: dict[datetime, tuple[float, float, float]],
    target_dt: datetime,
) -> tuple[float, float, float]:
    """Find hourly weather tuple closest to target_dt."""
    if not series:
        return (0.0, 0.0, 0.0)
    rounded = (target_dt + timedelta(minutes=30)).replace(
        minute=0, second=0, microsecond=0
    )
    if rounded in series:
        return series[rounded]
    closest_dt = min(series.keys(), key=lambda dt: abs((dt - target_dt).total_seconds()))
    return series[closest_dt]


def analyze_routes(
    origin: dict,
    destination: dict,
    departure_time_str: str | None,
    load_weight_lbs: float,
    interval_miles: int,
    use_demo_weather: bool = False,
) -> dict:
    """Orchestrate 3-route discovery, checkpoint sampling, weather risk scoring, and 0-48h heatmap."""
    t_start = time.perf_counter()
    departure_dt = parse_departure_time(departure_time_str)

    t_route_start = time.perf_counter()
    raw_routes, routing_source = fetch_three_routes(origin, destination)
    routing_elapsed = time.perf_counter() - t_route_start

    prepared_routes = []
    all_weather_coords: list[tuple[float, float]] = []
    corridor_points: list[tuple[float, float]] = []
    corridor_seen = set()

    max_eta_dt = departure_dt + timedelta(hours=48)

    for idx, raw in enumerate(raw_routes, start=1):
        checkpoints = sample_checkpoints(
            geometry=raw["geometry"],
            total_distance_miles=raw["distance_miles"],
            total_duration_minutes=raw["duration_minutes"],
            departure_dt=departure_dt,
            interval_miles=interval_miles,
        )
        for cp in checkpoints:
            all_weather_coords.append((cp["lat"], cp["lng"]))
            eta_dt = parse_departure_time(cp["eta"])
            if eta_dt > max_eta_dt:
                max_eta_dt = eta_dt

        corridor_sample = _downsample_geometry(
            raw["geometry"], CORRIDOR_MAX_POINTS_PER_ROUTE
        )
        for pt in corridor_sample:
            key = _coord_key(pt[0], pt[1])
            all_weather_coords.append((pt[0], pt[1]))
            if key not in corridor_seen:
                corridor_seen.add(key)
                corridor_points.append((pt[0], pt[1]))

        prepared_routes.append(
            {
                "id": f"route-{idx}",
                "label": raw["summary"] or f"Corridor {idx}",
                "distance_miles": raw["distance_miles"],
                "duration_minutes": raw["duration_minutes"],
                "geometry": raw["geometry"],
                "checkpoints": checkpoints,
            }
        )

    t_weather_start = time.perf_counter()
    weather_map, weather_source = fetch_weather_map(
        all_weather_coords,
        departure_dt,
        max_eta_dt,
        use_demo_weather=use_demo_weather,
    )
    weather_elapsed = time.perf_counter() - t_weather_start

    for route in prepared_routes:
        for cp in route["checkpoints"]:
            key = _coord_key(cp["lat"], cp["lng"])
            series = weather_map.get(key, {})
            wind_mph, rain_in_hr, snow_in_hr = _closest_weather(
                series, parse_departure_time(cp["eta"])
            )
            risk = evaluate_checkpoint_risk(
                wind_mph=wind_mph,
                rain_in_hr=rain_in_hr,
                snow_in_hr=snow_in_hr,
                load_weight_lbs=load_weight_lbs,
            )
            cp["weather"] = {
                "wind_mph": wind_mph,
                "rain_in_hr": rain_in_hr,
                "snow_in_hr": snow_in_hr,
            }
            cp["risk_score"] = risk["risk_score"]
            cp["risk_label"] = risk["risk_label"]
            cp["triggered_by"] = risk["triggered_by"]

        route["metrics"] = compute_route_metrics(
            route["checkpoints"], route["distance_miles"]
        )

    ranked_routes = rank_routes(prepared_routes)
    for route in ranked_routes:
        suffix = " (Recommended)" if route["is_recommended"] else ""
        route["name"] = f"Route {route['rank']}{suffix}"

    def _continuous_heatmap_intensity(
        wind_mph: float, rain_in_hr: float, snow_in_hr: float, risk_score: int
    ) -> float:
        wind_ratio = min(max(0.0, wind_mph) / 55.0, 1.0)
        rain_ratio = min(max(0.0, rain_in_hr) / 1.0, 1.0)
        snow_ratio = min(max(0.0, snow_in_hr) / 3.0, 1.0)
        weather_intensity = max(wind_ratio, rain_ratio, snow_ratio)

        if risk_score >= 5:
            intensity = 1.0
        elif risk_score == 4:
            intensity = max(0.86, weather_intensity)
        elif risk_score == 3:
            intensity = max(0.72, weather_intensity)
        elif risk_score == 2:
            intensity = max(0.58, weather_intensity)
        else:
            calm_ratio = min(
                1.0,
                max(
                    max(0.0, wind_mph) / 25.0,
                    max(0.0, rain_in_hr) / 0.10,
                    max(0.0, snow_in_hr) / 0.5,
                ),
            )
            intensity = 0.15 + calm_ratio * 0.33
        return round(min(1.0, max(0.15, intensity)), 3)

    heatmap_hours = []
    for hour_offset in range(49):
        target_dt = departure_dt + timedelta(hours=hour_offset)
        points = []
        for lat, lng in corridor_points:
            key = _coord_key(lat, lng)
            series = weather_map.get(key, {})
            wind_mph, rain_in_hr, snow_in_hr = _closest_weather(series, target_dt)
            risk = evaluate_checkpoint_risk(
                wind_mph=wind_mph,
                rain_in_hr=rain_in_hr,
                snow_in_hr=snow_in_hr,
                load_weight_lbs=load_weight_lbs,
            )
            intensity = _continuous_heatmap_intensity(
                wind_mph, rain_in_hr, snow_in_hr, risk["risk_score"]
            )
            points.append([round(lat, 4), round(lng, 4), intensity])
        heatmap_hours.append(
            {
                "hour_offset": hour_offset,
                "timestamp": format_iso_utc(target_dt),
                "points": points,
            }
        )

    recommended = ranked_routes[0]
    has_no_travel_warning = recommended["metrics"]["no_travel_miles"] > 0

    sample_stats = " ".join(
        f"h{h}={min(p[2] for p in heatmap_hours[h]['points']):.2f}..{max(p[2] for p in heatmap_hours[h]['points']):.2f}"
        for h in (0, 12, 24, 48)
        if h < len(heatmap_hours) and heatmap_hours[h]["points"]
    )
    total_elapsed = time.perf_counter() - t_start
    print(
        f"[analyze] routing={routing_elapsed:.2f}s weather={weather_elapsed:.2f}s total={total_elapsed:.2f}s {sample_stats}",
        flush=True,
    )

    return {
        "request": {
            "origin": origin,
            "destination": destination,
            "departure_time": format_iso_utc(departure_dt),
            "load_weight_lbs": load_weight_lbs,
            "interval_miles": interval_miles,
            "use_demo_weather": use_demo_weather,
        },
        "data_source": {
            "routing": routing_source,
            "weather": weather_source,
        },
        "recommended_route_id": recommended["id"],
        "has_no_travel_warning": has_no_travel_warning,
        "routes": ranked_routes,
        "heatmap_hours": heatmap_hours,
    }

