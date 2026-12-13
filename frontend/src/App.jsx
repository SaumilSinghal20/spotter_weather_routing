import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet.heat";

const RISK_COLORS = {
  Low: "#22c55e",
  Moderate: "#eab308",
  High: "#f97316",
  Severe: "#ef4444",
  "No Travel": "#7f1d1d",
};
const ROUTE_COLORS = ["#2563eb", "#9333ea", "#0f766e"];

function defaultDeparture() {
  const d = new Date(Date.now() + 24 * 3600 * 1000);
  d.setHours(8, 0, 0, 0);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    .toISOString().slice(0, 16);
}

const fmtTime = (iso) =>
  new Date(iso).toLocaleString([], {
    weekday: "short", month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit",
  });

export default function App() {
  const [form, setForm] = useState({
    origin: "Chicago, IL",
    destination: "Denver, CO",
    departure: defaultDeparture(),
    load_lb: 35000,
    sample_miles: 25,
  });
  const [plan, setPlan] = useState(null);
  const [selected, setSelected] = useState(0);
  const [heatHour, setHeatHour] = useState(0);
  const [showHeat, setShowHeat] = useState(true);
  const [playing, setPlaying] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const mapRef = useRef(null);
  const layerRef = useRef(null);
  const fittedRef = useRef(null);

  useEffect(() => {
    if (!mapRef.current) {
      mapRef.current = L.map("map").setView([39.5, -98.35], 4);
      L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
        attribution: "© OpenStreetMap contributors © CARTO", subdomains: "abcd", maxZoom: 19,
        maxZoom: 18,
      }).addTo(mapRef.current);
      layerRef.current = L.layerGroup().addTo(mapRef.current);
    }
  }, []);

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(
      () => setHeatHour((h) => (h >= 48 ? 0 : h + 1)), 450);
    return () => clearInterval(t);
  }, [playing]);

  useEffect(() => {
    if (!plan || !layerRef.current) return;
    const layers = layerRef.current;
    layers.clearLayers();

    if (showHeat && plan.heatmap.length) {
      const points = plan.heatmap
        .map((p) => [p.lat, p.lon, Math.max(p.scores[heatHour], 0.15) / 4])
        .filter((p) => p[2] > 0.04);
      L.heatLayer(points, {
        radius: 38, blur: 28, maxZoom: 10, minOpacity: 0.25,
        gradient: { 0.2: "#22c55e", 0.45: "#eab308", 0.65: "#f97316",
                    0.85: "#ef4444", 1: "#7f1d1d" },
      }).addTo(layers);
    }

    plan.routes.forEach((route) => {
      const active = route.id === selected;
      L.polyline(route.geometry, {
        color: ROUTE_COLORS[route.id % 3],
        weight: active ? 6 : 3,
        opacity: active ? 0.95 : 0.45,
        dashArray: route.recommended ? null : "6 6",
      }).addTo(layers)
        .bindTooltip(`${route.name}${route.recommended ? " ★ recommended" : ""}`)
        .on("click", () => setSelected(route.id));
    });

    const route = plan.routes[selected];
    route.checkpoints.forEach((cp) => {
      L.circleMarker([cp.lat, cp.lon], {
        radius: 6, color: "#fff", weight: 1.5,
        fillColor: RISK_COLORS[cp.risk], fillOpacity: 0.95,
      }).addTo(layers).bindPopup(
        `<b>Mile ${cp.mile} — ${cp.risk}</b><br/>ETA ${fmtTime(cp.eta)}<br/>` +
        `Wind ${cp.wind_mph.toFixed(0)} mph · Rain ${cp.rain_in_hr.toFixed(2)} in/hr` +
        ` · Snow ${cp.snow_in_hr.toFixed(2)} in/hr` +
        (cp.reasons.length ? `<br/>${cp.reasons.join("; ")}` : ""));
    });

    if (fittedRef.current !== plan) {
      fittedRef.current = plan;
      const bounds = L.latLngBounds(
        plan.routes.flatMap((r) => r.geometry));
      mapRef.current.fitBounds(bounds.pad(0.08));
    }
  }, [plan, selected, heatHour, showHeat]);

  async function submit(e) {
    e.preventDefault();
    setLoading(true);
    setError("");
    try {
      const res = await fetch("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...form,
          load_lb: Number(form.load_lb),
          sample_miles: Number(form.sample_miles),
          departure: new Date(form.departure).toISOString(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Something went wrong.");
      setPlan(data);
      setSelected(data.recommended_id);
      setHeatHour(0);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  const heatTime = useMemo(() => {
    if (!plan) return "";
    return fmtTime(new Date(
      new Date(plan.departure).getTime() + heatHour * 3600 * 1000).toISOString());
  }, [plan, heatHour]);

  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });

  return (
    <div className="app">
      <header>
        <h1>🚚 Spotter Weather-Aware Routing</h1>
        <p>Three routes, checkpoint weather at your ETA, load-aware risk,
           and a 48-hour corridor heatmap.</p>
      </header>

      <form className="panel form" onSubmit={submit}>
        <label>Origin
          <input value={form.origin} onChange={set("origin")} required />
        </label>
        <label>Destination
          <input value={form.destination} onChange={set("destination")} required />
        </label>
        <label>Departure
          <input type="datetime-local" value={form.departure}
                 onChange={set("departure")} required />
        </label>
        <label>Load (lb)
          <input type="number" min="1" max="100000" step="500"
                 value={form.load_lb} onChange={set("load_lb")} required />
        </label>
        <label>Weather every
          <select value={form.sample_miles} onChange={set("sample_miles")}>
            <option value={10}>10 miles</option>
            <option value={25}>25 miles</option>
            <option value={50}>50 miles</option>
          </select>
        </label>
        <button disabled={loading}>
          {loading ? "Checking routes & weather…" : "Plan safest route"}
        </button>
      </form>

      {error && <div className="error">{error}</div>}
      {plan && <div className="verdict">★ {plan.verdict}</div>}

      <div className="layout">
        <section className="map-wrap">
          <div id="map" />
          <div className="legend">
            {Object.entries(RISK_COLORS).map(([name, color]) => (
              <span key={name}><i style={{ background: color }} />{name}</span>
            ))}
          </div>
          {plan && (
            <div className="heat-controls">
              <button type="button" onClick={() => setPlaying(!playing)}>
                {playing ? "⏸ Pause" : "▶ Play"}
              </button>
              <input type="range" min="0" max="48" value={heatHour}
                     onChange={(e) => setHeatHour(Number(e.target.value))} />
              <span>+{heatHour}h · {heatTime}</span>
              <label className="toggle">
                <input type="checkbox" checked={showHeat}
                       onChange={(e) => setShowHeat(e.target.checked)} />
                Heatmap
              </label>
            </div>
          )}
        </section>

        <aside>
          {!plan && !loading && (
            <div className="panel hint">
              Try Chicago → Denver with a 35,000 lb load, then raise it past
              40,000 lb to see the load rules change checkpoint risk.
            </div>
          )}
          {plan?.routes.map((route) => (
            <button key={route.id} type="button"
                    className={`route-card ${route.id === selected ? "active" : ""}`}
                    onClick={() => setSelected(route.id)}>
              <div className="route-head">
                <span style={{ color: ROUTE_COLORS[route.id % 3] }}>
                  ● {route.name}
                </span>
                {route.recommended && <span className="badge">★ Recommended</span>}
                <span className="risk" style={{ background: RISK_COLORS[route.summary.worst_risk] }}>
                  Worst: {route.summary.worst_risk}
                </span>
              </div>
              <div className="route-stats">
                <span>{route.summary.distance_miles} mi</span>
                <span>{route.summary.duration_hours} h</span>
                <span>Arrives {fmtTime(route.summary.arrival)}</span>
                <span>Avg risk {route.summary.avg_risk}</span>
                <span>{route.summary.high_miles} high mi</span>
                <span>{route.summary.severe_miles} severe mi</span>
                {route.summary.no_travel_miles > 0 &&
                  <span className="danger">
                    {route.summary.no_travel_miles} no-travel mi
                  </span>}
              </div>
            </button>
          ))}
        </aside>
      </div>

      {plan && (
        <section className="panel">
          <h2>{plan.routes[selected].name} checkpoints — weather at ETA,
              every {plan.sample_miles} mi, load {plan.load_lb.toLocaleString()} lb</h2>
          <div className="table-wrap">
            <table>
              <thead><tr>
                <th>Mile</th><th>ETA</th><th>Wind</th><th>Rain</th>
                <th>Snow</th><th>Risk</th><th>Why</th>
              </tr></thead>
              <tbody>
                {plan.routes[selected].checkpoints.map((cp) => (
                  <tr key={cp.mile}>
                    <td>{cp.mile}</td>
                    <td>{fmtTime(cp.eta)}</td>
                    <td>{cp.wind_mph.toFixed(0)} mph</td>
                    <td>{cp.rain_in_hr.toFixed(2)} in/hr</td>
                    <td>{cp.snow_in_hr.toFixed(2)} in/hr</td>
                    <td><span className="risk"
                              style={{ background: RISK_COLORS[cp.risk] }}>
                      {cp.risk}</span></td>
                    <td>{cp.reasons.join("; ") || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="sources">{plan.sources}. ETA assumes steady progress
             along the route; weather is the nearest forecast hour.</p>
        </section>
      )}
    </div>
  );
}
