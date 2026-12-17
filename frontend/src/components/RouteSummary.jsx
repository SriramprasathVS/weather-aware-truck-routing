const RISK_COLORS = {
  1: '#16A34A',
  2: '#D97706',
  3: '#EA580C',
  4: '#DC2626',
  5: '#7E22CE',
}

function formatDuration(minutes) {
  const hrs = Math.floor(minutes / 60)
  const mins = Math.round(minutes % 60)
  return `${hrs}h ${mins}m`
}

function formatEtaShort(isoStr) {
  const dt = new Date(isoStr)
  if (Number.isNaN(dt.getTime())) return isoStr
  return dt.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function RouteSummary({
  analysis,
  selectedRouteId,
  onSelectRoute,
  onSelectCheckpoint,
}) {
  if (!analysis) {
    return (
      <div className="empty-state-card">
        Choose a route and load weight to compare weather risk across 3 corridors.
      </div>
    )
  }

  const { routes = [], data_source = {}, has_no_travel_warning } = analysis
  const selectedRoute = routes.find((r) => r.id === selectedRouteId) || routes[0]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {has_no_travel_warning && (
        <div className="warning-banner" role="alert">
          WARNING: No Travel conditions present on the best available route. Delay departure or
          reduce load/exposure before dispatching.
        </div>
      )}

      <div className="panel-card">
        <div className="source-badges">
          <span className="source-badge">
            Routing: {data_source.routing === 'osrm' ? 'OSRM live' : data_source.routing}
          </span>
          <span className="source-badge">
            Weather:{' '}
            {data_source.weather === 'open-meteo'
              ? 'Open-Meteo live'
              : data_source.weather === 'simulated_demo'
                ? 'Simulated demo'
                : 'Deterministic fallback'}
          </span>
        </div>

        <p className="section-label">Route comparison (safety priority)</p>

        {routes.map((route) => {
          const m = route.metrics
          const total = Math.max(route.distance_miles, 0.01)
          const isSelected = route.id === selectedRoute?.id
          const unselectedIndex = routes
            .filter((r) => r.id !== selectedRoute?.id)
            .findIndex((r) => r.id === route.id)
          const lineSwatch = isSelected
            ? { color: '#111827', dash: '' }
            : unselectedIndex % 2 === 0
              ? { color: '#475569', dash: '5 3' }
              : { color: '#0284C7', dash: '3 3' }

          return (
            <div
              key={route.id}
              className={`route-card ${isSelected ? 'selected' : ''}`}
              onClick={() => onSelectRoute(route.id)}
            >
              <div className="route-card-header">
                <div style={{ display: 'flex', alignItems: 'flex-start', gap: 7 }}>
                  <svg
                    className="route-swatch"
                    width="24"
                    height="10"
                    viewBox="0 0 24 10"
                    aria-hidden="true"
                  >
                    <line
                      x1="0"
                      y1="5"
                      x2="24"
                      y2="5"
                      stroke={lineSwatch.color}
                      strokeWidth={isSelected ? '3' : '2.5'}
                      strokeDasharray={lineSwatch.dash || undefined}
                    />
                  </svg>
                  <div>
                    <div className="route-name">{route.name}</div>
                    <div className="route-via">{route.label}</div>
                  </div>
                </div>
                <span className={`risk-badge risk-${m.max_risk_score}`}>
                  Max: {m.max_risk_label}
                </span>
              </div>

              <div className="route-stats">
                <span>{route.distance_miles.toFixed(1)} mi</span>
                <span>{formatDuration(route.duration_minutes)}</span>
                <span>Avg risk: {m.avg_risk_score.toFixed(2)}</span>
              </div>

              <div className="mileage-bar" title="Mileage distribution by risk tier">
                {[
                  ['low_miles', RISK_COLORS[1]],
                  ['moderate_miles', RISK_COLORS[2]],
                  ['high_miles', RISK_COLORS[3]],
                  ['severe_miles', RISK_COLORS[4]],
                  ['no_travel_miles', RISK_COLORS[5]],
                ].map(([key, color]) => {
                  const pct = (m[key] / total) * 100
                  if (pct <= 0) return null
                  return (
                    <div
                      key={key}
                      style={{ width: `${pct}%`, background: color }}
                    />
                  )
                })}
              </div>

              <div className="mileage-chips">
                {m.no_travel_miles > 0 && (
                  <span style={{ color: '#7E22CE', fontWeight: 600 }}>
                    No Travel: {m.no_travel_miles} mi
                  </span>
                )}
                {m.severe_miles > 0 && (
                  <span style={{ color: '#DC2626', fontWeight: 600 }}>
                    Severe: {m.severe_miles} mi
                  </span>
                )}
                {m.high_miles > 0 && (
                  <span style={{ color: '#EA580C', fontWeight: 600 }}>
                    High: {m.high_miles} mi
                  </span>
                )}
                {m.moderate_miles > 0 && (
                  <span style={{ color: '#D97706', fontWeight: 600 }}>
                    Mod: {m.moderate_miles} mi
                  </span>
                )}
                <span>Low: {m.low_miles} mi</span>
              </div>
            </div>
          )
        })}
      </div>

      {selectedRoute && (
        <div className="panel-card">
          <p className="section-label">
            Checkpoints — {selectedRoute.name} ({selectedRoute.checkpoints.length})
          </p>
          <div className="checkpoint-table-wrap">
            <table className="checkpoint-table">
              <thead>
                <tr>
                  <th>Mile</th>
                  <th>ETA</th>
                  <th>Wind</th>
                  <th>Precip</th>
                  <th>Risk</th>
                </tr>
              </thead>
              <tbody>
                {selectedRoute.checkpoints.map((cp) => {
                  const precip =
                    cp.weather.snow_in_hr > 0
                      ? `${cp.weather.snow_in_hr.toFixed(2)}" snow`
                      : `${cp.weather.rain_in_hr.toFixed(2)}" rain`
                  return (
                    <tr
                      key={cp.index}
                      className="checkpoint-row"
                      onClick={() => onSelectCheckpoint(cp)}
                      title={
                        cp.triggered_by?.length
                          ? `Triggered by: ${cp.triggered_by.join(', ')}`
                          : 'Normal driving conditions'
                      }
                    >
                      <td>{cp.mile.toFixed(0)}</td>
                      <td>{formatEtaShort(cp.eta)}</td>
                      <td>{cp.weather.wind_mph.toFixed(0)} mph</td>
                      <td>{precip}</td>
                      <td>
                        <span className={`risk-badge risk-${cp.risk_score}`}>
                          {cp.risk_label}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
