import { useEffect, useRef, useState } from 'react'
import L from 'leaflet'

const RISK_COLORS = {
  1: '#16A34A',
  2: '#D97706',
  3: '#EA580C',
  4: '#DC2626',
  5: '#7E22CE',
}

const HEAT_OPTIONS = {
  radius: 22,
  blur: 16,
  max: 1.0,
  maxZoom: 1,
  minOpacity: 0.22,
  pane: 'heatmapPane',
  gradient: {
    0.15: '#2563eb',
    0.3: '#06b6d4',
    0.45: '#22c55e',
    0.58: '#facc15',
    0.72: '#f97316',
    0.86: '#ef4444',
    1.0: '#9333ea',
  },
}

function buildGradientLut(gradientStops) {
  const canvas = document.createElement('canvas')
  canvas.width = 256
  canvas.height = 1
  const ctx = canvas.getContext('2d')
  const grad = ctx.createLinearGradient(0, 0, 256, 0)
  Object.entries(gradientStops).forEach(([stop, color]) => {
    grad.addColorStop(Number(stop), color)
  })
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, 256, 1)
  return ctx.getImageData(0, 0, 256, 1).data
}

/**
 * Custom radar-style Leaflet canvas heatmap layer created once and updated via setLatLngs().
 */
const RadarHeatLayer = L.Layer.extend({
  options: HEAT_OPTIONS,

  initialize(latlngs = [], options = {}) {
    L.setOptions(this, options)
    this._latlngs = latlngs
    this._canvas = null
    this._bufferCanvas = null
    this._lut = null
  },

  setOptions(options = {}) {
    L.setOptions(this, options)
    this._lut = buildGradientLut(this.options.gradient)
    this._redraw()
    return this
  },

  setLatLngs(latlngs) {
    this._latlngs = latlngs || []
    this._redraw()
    return this
  },

  redraw() {
    this._redraw()
    return this
  },

  onAdd(map) {
    this._map = map
    const pane = map.getPane(this.options.pane) || map.getPanes().overlayPane
    const canvas = L.DomUtil.create('canvas', 'leaflet-heatmap-layer')
    canvas.style.position = 'absolute'
    this._canvas = canvas
    this._bufferCanvas = document.createElement('canvas')
    this._lut = buildGradientLut(this.options.gradient)
    pane.appendChild(canvas)
    map.on('zoomstart', this._onZoomStart, this)
    map.on('moveend zoomend viewreset resize', this._resetAndShow, this)
    this._reset()
  },

  onRemove(map) {
    if (this._canvas && this._canvas.parentNode) {
      this._canvas.parentNode.removeChild(this._canvas)
    }
    map.off('zoomstart', this._onZoomStart, this)
    map.off('moveend zoomend viewreset resize', this._resetAndShow, this)
    this._canvas = null
    this._bufferCanvas = null
    this._map = null
  },

  _onZoomStart() {
    if (this._canvas) {
      this._canvas.style.visibility = 'hidden'
    }
  },

  _resetAndShow() {
    this._reset()
    if (this._canvas) {
      this._canvas.style.visibility = 'visible'
    }
  },

  _reset() {
    if (!this._map || !this._canvas) return
    const topLeft = this._map.containerPointToLayerPoint([0, 0])
    L.DomUtil.setPosition(this._canvas, topLeft)
    const size = this._map.getSize()
    this._canvas.width = size.x
    this._canvas.height = size.y
    this._bufferCanvas.width = size.x
    this._bufferCanvas.height = size.y
    this._redraw()
  },

  _redraw() {
    if (!this._map || !this._canvas || !this._bufferCanvas) return
    const width = this._canvas.width
    const height = this._canvas.height
    const outCtx = this._canvas.getContext('2d')
    outCtx.clearRect(0, 0, width, height)

    if (!this._latlngs || this._latlngs.length === 0 || width === 0 || height === 0) {
      return
    }

    const bufCtx = this._bufferCanvas.getContext('2d')
    bufCtx.clearRect(0, 0, width, height)
    bufCtx.globalCompositeOperation = 'lighten'

    const baseRadius = this.options.radius + this.options.blur
    const innerStop = Math.max(0.05, this.options.radius / baseRadius)
    const maxVal = this.options.max || 1.0

    for (let i = 0; i < this._latlngs.length; i += 1) {
      const [lat, lng, rawIntensity] = this._latlngs[i]
      const pt = this._map.latLngToContainerPoint([lat, lng])
      if (
        pt.x < -baseRadius ||
        pt.y < -baseRadius ||
        pt.x > width + baseRadius ||
        pt.y > height + baseRadius
      ) {
        continue
      }

      const norm = Math.max(0.15, Math.min(1.0, (rawIntensity || 0) / maxVal))
      const level = Math.round(norm * 255)
      const grad = bufCtx.createRadialGradient(pt.x, pt.y, 0, pt.x, pt.y, baseRadius)
      grad.addColorStop(0, `rgb(${level},${level},${level})`)
      grad.addColorStop(innerStop * 0.65, `rgb(${level},${level},${level})`)
      grad.addColorStop(1, 'rgb(0,0,0)')
      bufCtx.fillStyle = grad
      bufCtx.beginPath()
      bufCtx.arc(pt.x, pt.y, baseRadius, 0, Math.PI * 2)
      bufCtx.fill()
    }

    const bufData = bufCtx.getImageData(0, 0, width, height)
    const pixels = bufData.data
    const lut = this._lut
    const minOpacity = this.options.minOpacity

    for (let i = 0; i < pixels.length; i += 4) {
      const v = pixels[i]
      if (v <= 2) {
        pixels[i + 3] = 0
        continue
      }
      const lutIdx = v * 4
      pixels[i] = lut[lutIdx]
      pixels[i + 1] = lut[lutIdx + 1]
      pixels[i + 2] = lut[lutIdx + 2]
      const edgeFade = Math.min(1, v / 30)
      const alpha = Math.max(minOpacity * edgeFade, (v / 255) * 0.96 * edgeFade)
      pixels[i + 3] = Math.round(Math.min(1, alpha) * 255)
    }

    outCtx.putImageData(bufData, 0, 0)
  },
})

function formatHourTimestamp(isoStr) {
  if (!isoStr) return ''
  const dt = new Date(isoStr)
  if (Number.isNaN(dt.getTime())) return isoStr
  return dt.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatDuration(minutes) {
  const hrs = Math.floor(minutes / 60)
  const mins = Math.round(minutes % 60)
  return `${hrs}h ${mins}m`
}

function getCheckpointSizing(zoom) {
  if (zoom <= 5) return { radius: 4, weight: 1.25 }
  if (zoom < 8) return { radius: 5.5, weight: 1.5 }
  return { radius: 7, weight: 2 }
}

function getPeakIntensityInfo(points) {
  if (!points || points.length === 0) return { label: 'Calm', value: 0 }
  let peak = 0
  for (let i = 0; i < points.length; i += 1) {
    const val = points[i][2] || 0
    if (val > peak) peak = val
  }
  if (peak >= 0.98) return { label: 'No Travel', value: peak }
  if (peak >= 0.86) return { label: 'Severe', value: peak }
  if (peak >= 0.72) return { label: 'High', value: peak }
  if (peak >= 0.58) return { label: 'Moderate', value: peak }
  return { label: 'Calm', value: peak }
}

export default function MapView({
  analysis,
  selectedRouteId,
  onSelectRoute,
  focusedCheckpoint,
}) {
  const mapElRef = useRef(null)
  const mapRef = useRef(null)
  const routeLayerRef = useRef(null)
  const checkpointLayerRef = useRef(null)
  const heatLayerRef = useRef(null)
  const markersByIndexRef = useRef(new Map())
  const endpointMarkersRef = useRef([])
  const lastFitKeyRef = useRef('')

  const [hourOffset, setHourOffset] = useState(0)
  const [showHeatmap, setShowHeatmap] = useState(true)
  const [playing, setPlaying] = useState(false)
  const [mapZoom, setMapZoom] = useState(4)

  // Initialize Leaflet map centered on continental US with dedicated heatmapPane
  useEffect(() => {
    if (!mapElRef.current || mapRef.current) return

    const map = L.map(mapElRef.current, {
      center: [39.5, -98.35],
      zoom: 4,
      zoomControl: true,
      preferCanvas: true,
    })

    const heatmapPane = map.createPane('heatmapPane')
    heatmapPane.style.zIndex = 350
    heatmapPane.style.pointerEvents = 'none'

    const checkpointPane = map.createPane('checkpointPane')
    checkpointPane.style.zIndex = 450

    const handleZoomEnd = () => setMapZoom(map.getZoom())
    map.on('zoomend', handleZoomEnd)

    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }).addTo(map)

    const heatLayer = new RadarHeatLayer([], HEAT_OPTIONS)
    heatLayer.addTo(map)

    const routeGroup = L.layerGroup().addTo(map)
    const cpGroup = L.layerGroup().addTo(map)

    mapRef.current = map
    heatLayerRef.current = heatLayer
    routeLayerRef.current = routeGroup
    checkpointLayerRef.current = cpGroup

    return () => {
      map.off('zoomend', handleZoomEnd)
      if (heatLayerRef.current) {
        heatLayerRef.current.remove()
      }
      map.remove()
      mapRef.current = null
      heatLayerRef.current = null
      routeLayerRef.current = null
      checkpointLayerRef.current = null
    }
  }, [])

  useEffect(() => {
    setHourOffset(0)
    setPlaying(false)
  }, [analysis])

  useEffect(() => {
    if (!playing || !analysis?.heatmap_hours?.length) return
    const timer = setInterval(() => {
      setHourOffset((prev) => (prev >= 48 ? 0 : prev + 1))
    }, 350)
    return () => clearInterval(timer)
  }, [playing, analysis])

  // Update existing heatLayer strictly via setLatLngs() and refresh HEAT_OPTIONS on HMR
  useEffect(() => {
    if (!heatLayerRef.current) return
    heatLayerRef.current.setOptions(HEAT_OPTIONS)
    if (!showHeatmap || !analysis?.heatmap_hours?.length) {
      heatLayerRef.current.setLatLngs([])
      return
    }
    const hourData = analysis.heatmap_hours[hourOffset] || analysis.heatmap_hours[0]
    heatLayerRef.current.setLatLngs(hourData?.points || [])
  }, [analysis, hourOffset, showHeatmap])

  useEffect(() => {
    const map = mapRef.current
    const routeGroup = routeLayerRef.current
    const cpGroup = checkpointLayerRef.current
    if (!map || !routeGroup || !cpGroup) return

    routeGroup.clearLayers()
    cpGroup.clearLayers()
    markersByIndexRef.current.clear()
    endpointMarkersRef.current = []

    if (!analysis?.routes?.length) return

    const { radius: cpRadius, weight: cpWeight } = getCheckpointSizing(map.getZoom())

    const routes = analysis.routes
    const selectedRoute = routes.find((r) => r.id === selectedRouteId) || routes[0]
    const unselectedRoutes = routes.filter((r) => r.id !== selectedRoute.id)
    const unselectedStyles = [
      { color: '#475569', weight: 3.5, dashArray: '8 6' },
      { color: '#0284C7', weight: 3.5, dashArray: '4 6' },
    ]
    const boundsPoints = []

    // Draw unselected routes with white casing underneath so all 3 remain clearly visible
    unselectedRoutes.forEach((route, idx) => {
      const style = unselectedStyles[idx % unselectedStyles.length]
      route.geometry.forEach((pt) => boundsPoints.push(pt))

      const casing = L.polyline(route.geometry, {
        color: '#ffffff',
        weight: 6,
        opacity: 0.75,
        interactive: false,
      })
      casing.addTo(routeGroup)

      const line = L.polyline(route.geometry, {
        color: style.color,
        weight: style.weight,
        opacity: 0.9,
        dashArray: style.dashArray,
      })
      line.on('click', () => onSelectRoute(route.id))
      line.bindTooltip(
        `<div class="route-tooltip"><strong>${route.name}</strong><br/>${route.distance_miles.toFixed(1)} mi • ${formatDuration(route.duration_minutes)}</div>`,
        { sticky: true }
      )
      line.addTo(routeGroup)
    })

    // Selected route drawn last / on top with crisp white halo + solid #111827 stroke
    selectedRoute.geometry.forEach((pt) => boundsPoints.push(pt))
    L.polyline(selectedRoute.geometry, {
      color: '#ffffff',
      weight: 6.5,
      opacity: 0.88,
      interactive: false,
    }).addTo(routeGroup)

    const activeLine = L.polyline(selectedRoute.geometry, {
      color: '#111827',
      weight: 4,
      opacity: 0.98,
    })
    activeLine.bindTooltip(
      `<div class="route-tooltip"><strong>${selectedRoute.name}</strong><br/>${selectedRoute.distance_miles.toFixed(1)} mi • ${formatDuration(selectedRoute.duration_minutes)}</div>`,
      { sticky: true }
    )
    activeLine.addTo(routeGroup)

    // Intermediate checkpoints rendered above route polylines
    selectedRoute.checkpoints.forEach((cp) => {
      const color = RISK_COLORS[cp.risk_score] || RISK_COLORS[1]
      const triggeredList = (cp.triggered_by || []).filter(
        (item) => String(item).toLowerCase() !== 'none'
      )
      const triggered = triggeredList.length
        ? triggeredList.join(', ')
        : 'None (below thresholds)'
      const marker = L.circleMarker([cp.lat, cp.lng], {
        pane: 'checkpointPane',
        radius: cpRadius,
        fillColor: color,
        color: '#ffffff',
        weight: cpWeight,
        fillOpacity: 1,
      })
      marker.bindPopup(
        `<div style="font-size:12px;line-height:1.45;min-width:170px;color:#18181B;font-variant-numeric:tabular-nums">
          <strong>Mile ${cp.mile.toFixed(1)} — ${cp.risk_label}</strong><br/>
          ETA: ${formatHourTimestamp(cp.eta)}<br/>
          Wind: <strong>${cp.weather.wind_mph.toFixed(1)} mph</strong><br/>
          Rain: ${cp.weather.rain_in_hr.toFixed(2)} in/hr<br/>
          Snow: ${cp.weather.snow_in_hr.toFixed(2)} in/hr<br/>
          Triggered by: ${triggered}
        </div>`
      )
      marker.addTo(cpGroup)
      markersByIndexRef.current.set(cp.index, marker)
    })

    // Origin & Destination markers (larger than intermediate checkpoints)
    const orig = analysis.request?.origin
    const dest = analysis.request?.destination
    if (orig) {
      const origMarker = L.circleMarker([orig.lat, orig.lng], {
        pane: 'checkpointPane',
        radius: cpRadius + 2,
        fillColor: '#16A34A',
        color: '#ffffff',
        weight: 2,
        fillOpacity: 1,
      })
        .bindTooltip(`Origin: ${orig.name}`, { permanent: false })
        .addTo(cpGroup)
      endpointMarkersRef.current.push(origMarker)
    }
    if (dest) {
      const destMarker = L.circleMarker([dest.lat, dest.lng], {
        pane: 'checkpointPane',
        radius: cpRadius + 2,
        fillColor: '#111827',
        color: '#ffffff',
        weight: 2,
        fillOpacity: 1,
      })
        .bindTooltip(`Destination: ${dest.name}`, { permanent: false })
        .addTo(cpGroup)
      endpointMarkersRef.current.push(destMarker)
    }

    const fitKey = `${orig?.lat},${orig?.lng}->${dest?.lat},${dest?.lng}:${analysis.request?.departure_time}`
    if (boundsPoints.length > 1 && lastFitKeyRef.current !== fitKey) {
      lastFitKeyRef.current = fitKey
      map.fitBounds(boundsPoints, { padding: [45, 45] })
    }
  }, [analysis, selectedRouteId, onSelectRoute])

  // Resize checkpoint markers smoothly on zoom without rebuilding polylines
  useEffect(() => {
    const { radius, weight } = getCheckpointSizing(mapZoom)
    markersByIndexRef.current.forEach((marker) => {
      marker.setRadius(radius)
      marker.setStyle({ weight })
    })
    endpointMarkersRef.current.forEach((marker) => {
      marker.setRadius(radius + 2)
      marker.setStyle({ weight: 2 })
    })
  }, [mapZoom])

  useEffect(() => {
    if (!focusedCheckpoint || !mapRef.current) return
    const marker = markersByIndexRef.current.get(focusedCheckpoint.index)
    mapRef.current.panTo([focusedCheckpoint.lat, focusedCheckpoint.lng], { animate: true })
    if (marker) {
      marker.openPopup()
    }
  }, [focusedCheckpoint])

  const activeHour = analysis?.heatmap_hours?.[hourOffset]
  const peakInfo = getPeakIntensityInfo(activeHour?.points)

  return (
    <div className="map-pane">
      <div ref={mapElRef} className="map-container" />

      <div className="map-legend">
        <div className="legend-title">Risk Severity</div>
        {[
          [1, 'Low (<25 mph)'],
          [2, 'Moderate (25–34 mph)'],
          [3, 'High (35–44 mph)'],
          [4, 'Severe (45–54 mph)'],
          [5, 'No Travel (≥55 / Load)'],
        ].map(([score, label]) => (
          <div key={score} className="legend-row">
            <span className="legend-dot" style={{ background: RISK_COLORS[score] }} />
            <span>{label}</span>
          </div>
        ))}
        <div className="heatmap-scale-wrap">
          <div className="heatmap-scale-labels">
            <span>Calm</span>
            <span>Heatmap</span>
            <span>No Travel</span>
          </div>
          <div className="heatmap-scale-bar" />
        </div>
      </div>

      {analysis?.heatmap_hours?.length > 0 && (
        <div className="timeline-overlay">
          <div className="timeline-header">
            <span>
              <strong>Weather Heatmap:</strong> +{hourOffset}h (
              {formatHourTimestamp(activeHour?.timestamp)})
            </span>
            <div className="timeline-meta">
              <span className="peak-pill">
                Peak: {peakInfo.label} ({peakInfo.value.toFixed(2)})
              </span>
              <label className="toggle-label">
                <input
                  type="checkbox"
                  checked={showHeatmap}
                  onChange={(e) => setShowHeatmap(e.target.checked)}
                />
                Show heatmap
              </label>
            </div>
          </div>
          <div className="timeline-controls">
            <button
              type="button"
              className="play-btn"
              onClick={() => setPlaying((p) => !p)}
            >
              {playing ? 'Pause' : 'Play 48h'}
            </button>
            <input
              type="range"
              min="0"
              max="48"
              step="1"
              value={hourOffset}
              onChange={(e) => {
                setPlaying(false)
                setHourOffset(Number(e.target.value))
              }}
              className="timeline-slider"
              aria-label="Forecast hour offset 0 to 48 hours"
            />
            <span className="tabular-nums" style={{ fontSize: '0.74rem', minWidth: 46, textAlign: 'right' }}>
              {hourOffset} / 48h
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
