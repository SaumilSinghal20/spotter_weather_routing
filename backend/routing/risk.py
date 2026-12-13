"""Pure weather-risk rules from the Spotter assessment brief.

Kept dependency-free so every threshold can be unit-tested and explained
without Django, HTTP, or a database in the way.
"""

LEVELS = ["Low", "Moderate", "High", "Severe", "No Travel"]
SCORE = {name: i for i, name in enumerate(LEVELS)}


def _band(value, cuts):
    """cuts = upper bounds for Low/Moderate/High/Severe."""
    for i, cut in enumerate(cuts):
        if value < cut:
            return i
    return 4


def classify(wind_mph, rain_in_hr, snow_in_hr, load_lb):
    """Return (level_name, score, reasons) for one checkpoint.

    Thresholds are exactly the brief's table. Boundary values fall in the
    higher band (e.g. 25 mph is Moderate, 0.10 in/hr rain is Moderate),
    matching the ranges as written.
    """
    wind = _band(wind_mph, [25, 35, 45, 55])
    rain = _band(rain_in_hr, [0.10, 0.25, 0.50, 1.00])
    # Snow table: <0.5 Low, 0.5-1.0 Moderate, 1.0-2.0 High,
    # 2.0-3.0 Severe, >3.0 No Travel. Exactly 3.0 stays Severe.
    snow = _band(snow_in_hr, [0.5, 1.0, 2.0, 3.000001])

    score = max(wind, rain, snow)
    reasons = []
    if wind == score and wind > 0:
        reasons.append(f"wind {wind_mph:.0f} mph")
    if rain == score and rain > 0:
        reasons.append(f"rain {rain_in_hr:.2f} in/hr")
    if snow == score and snow > 0:
        reasons.append(f"snow {snow_in_hr:.2f} in/hr")

    # Load rules from the brief (wind-driven, applied after the table).
    if wind_mph >= 55:
        score = 4
        reasons.append("≥55 mph: no travel for any load")
    elif 45 <= wind_mph < 55 and load_lb > 30_000:
        score = 4
        reasons.append("45–54 mph with load >30,000 lb: no travel")
    elif 35 <= wind_mph < 45 and load_lb > 40_000:
        score = max(score, 3)
        reasons.append("35–44 mph with load >40,000 lb: severe")

    return LEVELS[score], score, reasons


def rank_key(summary):
    """Recommendation ordering.

    The brief ranks by fewest Severe miles, fewest High miles, lowest
    average risk, then shortest time. No-Travel miles are placed first
    because a route that must not be driven can never be recommended
    over one that can.
    """
    return (
        summary["no_travel_miles"],
        summary["severe_miles"],
        summary["high_miles"],
        summary["avg_risk"],
        summary["duration_hours"],
    )
