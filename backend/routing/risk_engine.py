"""Weather and load-weight risk classification engine for truck routing."""

RISK_LABELS = {
    1: "Low",
    2: "Moderate",
    3: "High",
    4: "Severe",
    5: "No Travel",
}

RISK_INTENSITY = {
    1: 0.15,
    2: 0.35,
    3: 0.65,
    4: 0.85,
    5: 1.0,
}

RISK_METRIC_KEYS = {
    1: "low_miles",
    2: "moderate_miles",
    3: "high_miles",
    4: "severe_miles",
    5: "no_travel_miles",
}


def classify_wind(wind_mph: float) -> int:
    """Classify wind speed (mph) into 1..5 risk score."""
    w = max(0.0, float(wind_mph))
    if w < 25.0:
        return 1
    if w < 35.0:
        return 2
    if w < 45.0:
        return 3
    if w < 55.0:
        return 4
    return 5


def classify_rain(rain_in_hr: float) -> int:
    """Classify rainfall rate (in/hr) into 1..5 risk score."""
    r = max(0.0, float(rain_in_hr))
    if r < 0.10:
        return 1
    if r <= 0.25:
        return 2
    if r <= 0.50:
        return 3
    if r <= 1.00:
        return 4
    return 5


def classify_snow(snow_in_hr: float) -> int:
    """Classify snowfall rate (in/hr) into 1..5 risk score."""
    s = max(0.0, float(snow_in_hr))
    if s < 0.5:
        return 1
    if s <= 1.0:
        return 2
    if s <= 2.0:
        return 3
    if s <= 3.0:
        return 4
    return 5


def evaluate_checkpoint_risk(
    wind_mph: float,
    rain_in_hr: float,
    snow_in_hr: float,
    load_weight_lbs: float,
) -> dict:
    """Evaluate combined weather + load-weight risk for a single point."""
    w = max(0.0, float(wind_mph))
    r = max(0.0, float(rain_in_hr))
    s = max(0.0, float(snow_in_hr))
    weight = max(0.0, float(load_weight_lbs))

    scores = {
        "wind": classify_wind(w),
        "rain": classify_rain(r),
        "snow": classify_snow(s),
    }

    base_score = max(scores.values())
    triggered_by = (
        [hazard for hazard, score in scores.items() if score == base_score]
        if base_score > 1
        else []
    )

    final_score = base_score

    # Load-weight rules applied AFTER base risk; can only upgrade severity.
    load_upgraded = False
    if w >= 55.0 and final_score < 5:
        final_score = 5
        load_upgraded = True
    elif 45.0 <= w < 55.0 and weight > 30000.0 and final_score < 5:
        final_score = 5
        load_upgraded = True
    elif 35.0 <= w < 45.0 and weight > 40000.0 and final_score < 4:
        final_score = 4
        load_upgraded = True

    if load_upgraded:
        if "wind" not in triggered_by:
            triggered_by.append("wind")
        triggered_by.append("load_rule")

    return {
        "risk_score": final_score,
        "risk_label": RISK_LABELS[final_score],
        "intensity": RISK_INTENSITY[final_score],
        "triggered_by": triggered_by,
    }


def assign_segment_miles(checkpoints: list[dict], total_distance_miles: float) -> None:
    """Assign midpoint-Voronoi segment_miles to each checkpoint so they sum to total_distance_miles."""
    n = len(checkpoints)
    if n == 0:
        return
    if n == 1:
        checkpoints[0]["segment_miles"] = round(max(0.0, total_distance_miles), 2)
        return

    raw_segments = []
    for i in range(n):
        if i == 0:
            seg = (checkpoints[1]["mile"] - checkpoints[0]["mile"]) / 2.0
        elif i == n - 1:
            seg = (checkpoints[n - 1]["mile"] - checkpoints[n - 2]["mile"]) / 2.0
        else:
            seg = (checkpoints[i + 1]["mile"] - checkpoints[i - 1]["mile"]) / 2.0
        raw_segments.append(max(0.0, seg))

    target_total = round(max(0.0, total_distance_miles), 2)
    rounded = [round(s, 2) for s in raw_segments]
    diff = round(target_total - sum(rounded), 2)
    if rounded:
        rounded[-1] = round(max(0.0, rounded[-1] + diff), 2)

    for cp, seg_miles in zip(checkpoints, rounded):
        cp["segment_miles"] = seg_miles


def compute_route_metrics(checkpoints: list[dict], total_distance_miles: float) -> dict:
    """Aggregate mileage per risk tier and distance-weighted average risk score."""
    assign_segment_miles(checkpoints, total_distance_miles)

    buckets = {
        "no_travel_miles": 0.0,
        "severe_miles": 0.0,
        "high_miles": 0.0,
        "moderate_miles": 0.0,
        "low_miles": 0.0,
    }
    weighted_sum = 0.0
    total_seg = 0.0
    max_score = 1

    for cp in checkpoints:
        seg = cp["segment_miles"]
        score = cp["risk_score"]
        buckets[RISK_METRIC_KEYS[score]] += seg
        weighted_sum += score * seg
        total_seg += seg
        if score > max_score:
            max_score = score

    avg_risk_score = (weighted_sum / total_seg) if total_seg > 0 else float(max_score)

    return {
        "no_travel_miles": round(buckets["no_travel_miles"], 2),
        "severe_miles": round(buckets["severe_miles"], 2),
        "high_miles": round(buckets["high_miles"], 2),
        "moderate_miles": round(buckets["moderate_miles"], 2),
        "low_miles": round(buckets["low_miles"], 2),
        "avg_risk_score": round(avg_risk_score, 3),
        "max_risk_score": max_score,
        "max_risk_label": RISK_LABELS[max_score],
    }


def rank_routes(routes: list[dict]) -> list[dict]:
    """Sort routes by safety-first priority tuple and tag the recommended route."""
    sorted_routes = sorted(
        routes,
        key=lambda r: (
            r["metrics"]["no_travel_miles"],
            r["metrics"]["severe_miles"],
            r["metrics"]["high_miles"],
            r["metrics"]["avg_risk_score"],
            r["duration_minutes"],
        ),
    )

    for idx, route in enumerate(sorted_routes, start=1):
        route["rank"] = idx
        route["is_recommended"] = idx == 1

    return sorted_routes

