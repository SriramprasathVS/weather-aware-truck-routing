import { useState } from 'react'
import { analyzeRoutes } from './api'
import RouteForm from './components/RouteForm'
import RouteSummary from './components/RouteSummary'
import MapView from './components/MapView'

export default function App() {
  const [analysis, setAnalysis] = useState(null)
  const [selectedRouteId, setSelectedRouteId] = useState(null)
  const [focusedCheckpoint, setFocusedCheckpoint] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const handleAnalyze = async (payload) => {
    setLoading(true)
    setError('')
    try {
      const data = await analyzeRoutes(payload)
      setAnalysis(data)
      setSelectedRouteId(data.recommended_route_id || data.routes?.[0]?.id || null)
      setFocusedCheckpoint(null)
    } catch (err) {
      setError(err.message || 'Failed to analyze routes.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <header className="app-header">
          <div>
            <h1 className="app-title">Weather-Aware Truck Routing</h1>
            <p className="app-subtitle">
              Weather, load weight &amp; ETA route comparison
            </p>
          </div>
        </header>

        <RouteForm onSubmit={handleAnalyze} loading={loading} />

        {error && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}

        <RouteSummary
          analysis={analysis}
          selectedRouteId={selectedRouteId}
          onSelectRoute={(id) => {
            setSelectedRouteId(id)
            setFocusedCheckpoint(null)
          }}
          onSelectCheckpoint={(cp) => setFocusedCheckpoint({ ...cp })}
        />
      </aside>

      <main className="map-pane">
        <MapView
          analysis={analysis}
          selectedRouteId={selectedRouteId}
          onSelectRoute={setSelectedRouteId}
          focusedCheckpoint={focusedCheckpoint}
        />
      </main>
    </div>
  )
}
