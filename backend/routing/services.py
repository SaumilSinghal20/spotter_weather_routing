"""External data + route analysis.

Free, key-less APIs so the hosted demo works without secrets:
- Geocoding: OpenStreetMap Nominatim
- Routing:   OSRM public router (alternatives, plus waypoint fallbacks
             so we can always show 3 genuinely different options)
- Weather:   Open-Meteo hourly forecast (wind mph, rain/snow in/hr)
"""
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

from .risk import classify, rank_key

HEADERS = {"User-Agent": "SpotterWeatherRouting/1.0 (assessment demo)"}
MILE_M = 1609.344
_WEATHER_CACHE = {}
_WEATHER_CACHE_LOCK = threading.Lock()
_WEATHER_CACHE_TTL_S = 900


class PlanError(Exception):
    pass


# ---------------------------------------------------------------- geo utils
def haversine_miles(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def geocode(place):
    r = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": place, "format": "jsonv2", "limit": 1},
        headers=HEADERS, timeout=15,
    )
    r.raise_for_status()
    hits = r.json()
    if not hits:
        raise PlanError(f"Could not find “{place}”. Try adding a state/country.")
    h = hits[0]
    return {"name": h["display_name"], "lat": float(h["lat"]), "lon": float(h["lon"])}


# ------------------------------------------------------------------- routes
def _osrm(coords, alternatives=0):
    path = ";".join(f"{lon},{lat}" for lat, lon in coords)
    r = requests.get(
        f"https://router.project-osrm.org/route/v1/driving/{path}",
        params={"alternatives": alternatives, "overview": "full",
                "geometries": "geojson"},
        headers=HEADERS, timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        return []
    return data["routes"]


def _midpoint(route):
    pts = route["geometry"]["coordinates"]
    return pts[len(pts) // 2][::-1]  # [lat, lon]


def get_three_routes(origin, destination):
    o = (origin["lat"], origin["lon"])
    d = (destination["lat"], destination["lon"])
    routes = _osrm([o, d], alternatives=3)

    if len(routes) < 3:
        # OSRM often returns only 1-2 alternatives on long hauls. Generate
        # real alternatives by routing via offset waypoints either side of
        # the corridor, then keep the ones that are actually distinct.
        lat_span, lon_span = d[0] - o[0], d[1] - o[1]
        length = math.hypot(lat_span, lon_span) or 1
        # Unit perpendicular to the origin->destination line.
        perp = (-lon_span / length, lat_span / length)
        candidates = []
        for frac in (0.35, 0.5, 0.65):
            for offset in (0.7, -0.7, 1.4, -1.4):
                wp = (o[0] + lat_span * frac + perp[0] * offset,
                      o[1] + lon_span * frac + perp[1] * offset)
                candidates.append(wp)

        def fetch(wp):
            try:
                found = _osrm([o, wp, d])
                return found[0] if found else None
            except requests.RequestException:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            extras = [r for r in pool.map(fetch, candidates) if r]

        # Shortest first; accept only routes whose midpoint is >25 mi from
        # every route already chosen, so options differ meaningfully.
        extras.sort(key=lambda r: r["distance"])
        for extra in extras:
            if len(routes) >= 3:
                break
            if all(haversine_miles(_midpoint(extra), _midpoint(r)) > 25
                   for r in routes):
                routes.append(extra)

    if not routes:
        raise PlanError("No driving route found between those places.")
    routes.sort(key=lambda r: r["duration"])
    return routes[:3]


def sample_checkpoints(route, every_miles):
    """Points every `every_miles` along the geometry, with distance along."""
    coords = [(lat, lon) for lon, lat in route["geometry"]["coordinates"]]
    total_miles = route["distance"] / MILE_M
    targets = []
    d = 0.0
    while d < total_miles:
        targets.append(d)
        d += every_miles
    targets.append(total_miles)

    points, ti, travelled = [], 0, 0.0
    for i in range(1, len(coords)):
        seg = haversine_miles(coords[i - 1], coords[i])
        while ti < len(targets) and travelled + seg >= targets[ti]:
            frac = 0 if seg == 0 else (targets[ti] - travelled) / seg
            lat = coords[i - 1][0] + (coords[i][0] - coords[i - 1][0]) * frac
            lon = coords[i - 1][1] + (coords[i][1] - coords[i - 1][1]) * frac
            points.append({"lat": lat, "lon": lon, "mile": round(targets[ti], 1)})
            ti += 1
        travelled += seg
    while ti < len(targets):  # geometry shorter than reported distance
        points.append({"lat": coords[-1][0], "lon": coords[-1][1],
                       "mile": round(targets[ti], 1)})
        ti += 1
    return points


# ------------------------------------------------------------------ weather
def _forecast_days_for(max_when):
    today_utc = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)
    span_days = math.ceil((max_when.astimezone(timezone.utc) - today_utc).total_seconds() / 86400)
    return max(1, min(16, span_days + 1))


def fetch_weather(points, forecast_days=16):
    """Hourly forecast per point. Points are deduped to ~1 km grid cells,
    cached briefly, and fetched with backoff so public APIs don't 429."""
    now = time.monotonic()
    cells = {}
    missing_keys = []
    with _WEATHER_CACHE_LOCK:
        for p in points:
            key = (round(p["lat"], 1), round(p["lon"], 1))
            if key in cells:
                continue
            cached = _WEATHER_CACHE.get((key[0], key[1], forecast_days))
            if cached and now - cached[0] < _WEATHER_CACHE_TTL_S:
                cells[key] = cached[1]
            else:
                cells[key] = None
                missing_keys.append(key)

    def fetch_chunk(chunk):
        params = {
            "latitude": ",".join(str(k[0]) for k in chunk),
            "longitude": ",".join(str(k[1]) for k in chunk),
            "hourly": "wind_speed_10m,rain,snowfall",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "forecast_days": forecast_days,
            "timezone": "UTC",
        }
        for attempt in range(3):
            r = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params=params, headers=HEADERS, timeout=30,
            )
            if r.status_code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            if r.status_code == 429:
                break  # shared-host IP rate limit: use fallback below
            r.raise_for_status()
            data = r.json()
            return chunk, data if isinstance(data, list) else [data]
        # Fallback: MET Norway (free, no key) per point. Convert units to
        # mph and inches/hour; precipitation at/below freezing counts as snow.
        def fetch_met(point):
            lat, lon = point
            mr = requests.get(
                "https://api.met.no/weatherapi/locationforecast/2.0/compact",
                params={"lat": lat, "lon": lon}, headers=HEADERS, timeout=20,
            )
            mr.raise_for_status()
            series = mr.json()["properties"]["timeseries"]
            times, wind, rain, snow = [], [], [], []
            for entry in series:
                details = entry["data"]["instant"]["details"]
                precip_mm = (entry["data"].get("next_1_hours", {})
                             .get("details", {}).get("precipitation_amount", 0) or 0)
                precip_in = precip_mm / 25.4
                is_snow = details.get("air_temperature", 10) <= 0
                times.append(entry["time"].replace("Z", ""))
                wind.append(round(details.get("wind_speed", 0) * 2.23694, 1))
                rain.append(0 if is_snow else precip_in)
                snow.append(precip_in if is_snow else 0)
            return {"hourly": {"time": times, "wind_speed_10m": wind,
                               "rain": rain, "snowfall": snow}}
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(fetch_met, chunk))
        return chunk, results

    chunks = [missing_keys[i:i + 20] for i in range(0, len(missing_keys), 20)]
    if chunks:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for chunk, results in pool.map(fetch_chunk, chunks):
                ts = time.monotonic()
                with _WEATHER_CACHE_LOCK:
                    for key, result in zip(chunk, results):
                        hourly = result["hourly"]
                        cells[key] = hourly
                        _WEATHER_CACHE[(key[0], key[1], forecast_days)] = (ts, hourly)
    return cells


def weather_at(hourly, when):
    """Nearest forecast hour to `when` (aware UTC datetime)."""
    times = hourly["time"]
    target = when.astimezone(timezone.utc).replace(tzinfo=None)
    # Hourly series is contiguous from midnight UTC today; index by offset.
    start = datetime.fromisoformat(times[0])
    idx = round((target - start).total_seconds() / 3600)
    idx = max(0, min(idx, len(times) - 1))
    return {
        "wind_mph": hourly["wind_speed_10m"][idx] or 0,
        "rain_in_hr": hourly["rain"][idx] or 0,
        "snow_in_hr": hourly["snowfall"][idx] or 0,
        "forecast_hour": times[idx] + "Z",
    }


# ------------------------------------------------------------------ heatmap
def corridor_points(routes, every_miles=90):
    """Grid of points around all routes: on-route plus perpendicular offsets,
    so the heat layer covers the corridor, not just the line."""
    seen, points = set(), []
    for route in routes:
        for p in sample_checkpoints(route, every_miles):
            for dlat, dlon in ((0, 0), (0.45, 0), (-0.45, 0), (0, 0.45), (0, -0.45)):
                lat, lon = round(p["lat"] + dlat, 2), round(p["lon"] + dlon, 2)
                if (lat, lon) not in seen:
                    seen.add((lat, lon))
                    points.append({"lat": lat, "lon": lon})
    return points[:90]


def build_heatmap(routes, departure, load_lb, weather_cells, points=None,
                  forecast_days=16):
    if points is None:
        points = corridor_points(routes)
    missing = [p for p in points
               if (round(p["lat"], 1), round(p["lon"], 1)) not in weather_cells]
    if missing:
        weather_cells.update(fetch_weather(missing, forecast_days=forecast_days))
    out = []
    for p in points:
        hourly = weather_cells[(round(p["lat"], 1), round(p["lon"], 1))]
        scores = []
        for hour in range(49):  # 0..48h slider
            w = weather_at(hourly, departure + timedelta(hours=hour))
            _, score, _ = classify(w["wind_mph"], w["rain_in_hr"],
                                   w["snow_in_hr"], load_lb)
            scores.append(score)
        out.append({"lat": p["lat"], "lon": p["lon"], "scores": scores})
    return out


# -------------------------------------------------------------------- plan
def build_plan(origin_q, destination_q, departure, load_lb, every_miles):
    origin, destination = geocode(origin_q), geocode(destination_q)
    raw_routes = get_three_routes(origin, destination)

    sampled = [sample_checkpoints(r, every_miles) for r in raw_routes]
    heat_points = corridor_points(raw_routes)
    max_duration_h = max(r["duration"] / 3600 for r in raw_routes)
    max_when = departure + timedelta(hours=max(48.0, max_duration_h))
    forecast_days = _forecast_days_for(max_when)
    all_points = [p for pts in sampled for p in pts] + heat_points
    weather_cells = fetch_weather(all_points, forecast_days=forecast_days)

    routes = []
    for idx, (raw, checkpoints) in enumerate(zip(raw_routes, sampled)):
        total_miles = raw["distance"] / MILE_M
        duration_h = raw["duration"] / 3600
        enriched = []
        for j, cp in enumerate(checkpoints):
            # ETA assumes steady progress: time scales with distance covered.
            eta = departure + timedelta(hours=duration_h * cp["mile"] / total_miles)
            hourly = weather_cells[(round(cp["lat"], 1), round(cp["lon"], 1))]
            w = weather_at(hourly, eta)
            level, score, reasons = classify(
                w["wind_mph"], w["rain_in_hr"], w["snow_in_hr"], load_lb)
            # Miles this checkpoint represents (half-interval at the ends).
            prev_m = checkpoints[j - 1]["mile"] if j else cp["mile"]
            next_m = (checkpoints[j + 1]["mile"]
                      if j + 1 < len(checkpoints) else cp["mile"])
            enriched.append({
                **cp, **w, "eta": eta.isoformat(), "risk": level,
                "score": score, "reasons": reasons,
                "segment_miles": round((next_m - prev_m) / 2
                                       if 0 < j < len(checkpoints) - 1
                                       else abs(next_m - prev_m) / 2, 1),
            })

        def miles_at(level):
            return round(sum(c["segment_miles"] for c in enriched
                             if c["risk"] == level), 1)

        summary = {
            "distance_miles": round(total_miles),
            "duration_hours": round(duration_h, 1),
            "arrival": (departure + timedelta(hours=duration_h)).isoformat(),
            "avg_risk": round(
                sum(c["score"] * c["segment_miles"] for c in enriched)
                / max(total_miles, 1), 2),
            "worst_risk": max(enriched, key=lambda c: c["score"])["risk"],
            "high_miles": miles_at("High"),
            "severe_miles": miles_at("Severe"),
            "no_travel_miles": miles_at("No Travel"),
        }
        # Downsample geometry for display (~800 pts/route): full OSRM
        # geometry is 10k+ points, which makes the map sluggish for no
        # visible gain. Checkpoints above use the full geometry.
        coords = raw["geometry"]["coordinates"]
        step = max(1, len(coords) // 800)
        display = coords[::step]
        if display[-1] != coords[-1]:
            display.append(coords[-1])
        routes.append({
            "id": idx,
            "name": f"Route {chr(65 + idx)}",
            "geometry": [[round(lat, 5), round(lon, 5)] for lon, lat in display],
            "checkpoints": enriched,
            "summary": summary,
        })

    recommended = min(routes, key=lambda r: rank_key(r["summary"]))
    for r in routes:
        r["recommended"] = r is recommended
    rec = recommended["summary"]
    if rec["no_travel_miles"] > 0:
        verdict = (f"Every route crosses no-travel weather. {recommended['name']} "
                   f"has the least ({rec['no_travel_miles']} mi) — delaying "
                   "departure is safer than driving any of these now.")
    else:
        verdict = (f"{recommended['name']} is recommended: {rec['severe_miles']} "
                   f"severe mi, {rec['high_miles']} high mi, average risk "
                   f"{rec['avg_risk']}, {rec['duration_hours']} h drive.")

    return {
        "origin": origin,
        "destination": destination,
        "departure": departure.isoformat(),
        "load_lb": load_lb,
        "sample_miles": every_miles,
        "routes": routes,
        "recommended_id": recommended["id"],
        "verdict": verdict,
        "heatmap": build_heatmap(
            raw_routes, departure, load_lb, weather_cells,
            points=heat_points, forecast_days=forecast_days),
        "sources": "Routing: OSRM · Geocoding: Nominatim · Weather: Open-Meteo",
    }
