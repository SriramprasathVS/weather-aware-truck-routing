import { useEffect, useRef, useState } from 'react'
import { searchLocations } from '../api'
import DateTimeClockPicker from './DateTimeClockPicker'

export const ROUTE_PRESETS = [
  {
    id: 'den-chi',
    shortLabel: 'DEN → CHI',
    title: 'Denver, CO → Chicago, IL',
    origin: { name: 'Denver, CO', lat: 39.7392, lng: -104.9903 },
    destination: { name: 'Chicago, IL', lat: 41.8781, lng: -87.6298 },
  },
  {
    id: 'dal-kc',
    shortLabel: 'DAL → KC',
    title: 'Dallas, TX → Kansas City, MO',
    origin: { name: 'Dallas, TX', lat: 32.7767, lng: -96.797 },
    destination: { name: 'Kansas City, MO', lat: 39.0997, lng: -94.5786 },
  },
  {
    id: 'sea-slc',
    shortLabel: 'SEA → SLC',
    title: 'Seattle, WA → Salt Lake City, UT',
    origin: { name: 'Seattle, WA', lat: 47.6062, lng: -122.3321 },
    destination: { name: 'Salt Lake City, UT', lat: 40.7608, lng: -111.891 },
  },
]

const LOAD_PRESETS = [15000, 35000, 45000]
const INTERVAL_OPTIONS = [10, 25, 50]

function defaultDepartureLocal() {
  const dt = new Date(Date.now() + 60 * 60 * 1000)
  dt.setMinutes(0, 0, 0)
  const pad = (n) => String(n).padStart(2, '0')
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`
}

function LocationField({ label, value, onSelect }) {
  const [query, setQuery] = useState(value?.name || '')
  const [suggestions, setSuggestions] = useState([])
  const [open, setOpen] = useState(false)
  const [searching, setSearching] = useState(false)
  const skipNextFetchRef = useRef(true)

  useEffect(() => {
    skipNextFetchRef.current = true
    setQuery(value?.name || '')
    setSuggestions([])
    setOpen(false)
  }, [value?.name, value?.lat, value?.lng])

  useEffect(() => {
    if (skipNextFetchRef.current) {
      skipNextFetchRef.current = false
      return
    }
    const trimmed = query.trim()
    if (trimmed.length < 2) {
      setSuggestions([])
      setOpen(false)
      return
    }

    const controller = new AbortController()
    const timer = setTimeout(async () => {
      try {
        setSearching(true)
        const results = await searchLocations(trimmed, controller.signal)
        setSuggestions(results)
        setOpen(results.length > 0)
      } catch (err) {
        if (err.name !== 'AbortError') {
          setSuggestions([])
          setOpen(false)
        }
      } finally {
        setSearching(false)
      }
    }, 400)

    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query])

  return (
    <div className="field-group">
      <div className="field-label">
        <span>{label}</span>
        {value && (
          <span className="coord-hint">
            {value.lat.toFixed(2)}, {value.lng.toFixed(2)}
          </span>
        )}
      </div>
      <input
        type="text"
        className="text-input"
        value={query}
        placeholder="Search city..."
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => {
          if (suggestions.length > 0) setOpen(true)
        }}
        onBlur={() => {
          setTimeout(() => setOpen(false), 180)
        }}
      />
      {searching && (
        <div className="coord-hint" style={{ marginTop: 3 }}>
          Searching Open-Meteo...
        </div>
      )}
      {open && suggestions.length > 0 && (
        <div className="autocomplete-list">
          {suggestions.map((item) => (
            <button
              key={item.id}
              type="button"
              className="autocomplete-item"
              onMouseDown={(e) => {
                e.preventDefault()
                skipNextFetchRef.current = true
                setQuery(item.name)
                setOpen(false)
                onSelect({ name: item.name, lat: item.lat, lng: item.lng })
              }}
            >
              {item.name}{' '}
              <span className="coord-hint">
                ({item.lat.toFixed(2)}, {item.lng.toFixed(2)})
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export default function RouteForm({ onSubmit, loading }) {
  const [origin, setOrigin] = useState(ROUTE_PRESETS[0].origin)
  const [destination, setDestination] = useState(ROUTE_PRESETS[0].destination)
  const [activePreset, setActivePreset] = useState(ROUTE_PRESETS[0].id)
  const [departureLocal, setDepartureLocal] = useState(defaultDepartureLocal)
  const [loadWeight, setLoadWeight] = useState(35000)
  const [intervalMiles, setIntervalMiles] = useState(25)
  const [useDemoWeather, setUseDemoWeather] = useState(false)

  const handlePreset = (preset) => {
    setActivePreset(preset.id)
    setOrigin(preset.origin)
    setDestination(preset.destination)
  }

  const handleSubmit = (e) => {
    e.preventDefault()
    if (!origin || !destination) return

    const parsedDate = departureLocal ? new Date(departureLocal) : new Date(Date.now() + 3600000)
    const isoDeparture = Number.isNaN(parsedDate.getTime())
      ? new Date(Date.now() + 3600000).toISOString()
      : parsedDate.toISOString()

    onSubmit({
      origin,
      destination,
      departure_time: isoDeparture,
      load_weight_lbs: Number(loadWeight) || 0,
      interval_miles: Number(intervalMiles) || 25,
      use_demo_weather: useDemoWeather,
    })
  }

  return (
    <form className="panel-card" onSubmit={handleSubmit}>
      <p className="section-label">Quick US corridors</p>
      <div className="preset-grid">
        {ROUTE_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            title={preset.title}
            className={`preset-btn ${activePreset === preset.id ? 'active' : ''}`}
            onClick={() => handlePreset(preset)}
          >
            {preset.shortLabel}
          </button>
        ))}
      </div>

      <LocationField
        label="Origin"
        value={origin}
        onSelect={(loc) => {
          setActivePreset('')
          setOrigin(loc)
        }}
      />

      <LocationField
        label="Destination"
        value={destination}
        onSelect={(loc) => {
          setActivePreset('')
          setDestination(loc)
        }}
      />

      <div className="two-col">
        <div className="field-group">
          <label className="field-label" htmlFor="departure-input">
            Departure
          </label>
          <DateTimeClockPicker
            id="departure-input"
            value={departureLocal}
            onChange={setDepartureLocal}
          />
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="interval-select">
            Sample interval
          </label>
          <select
            id="interval-select"
            className="select-input"
            value={intervalMiles}
            onChange={(e) => setIntervalMiles(Number(e.target.value))}
          >
            {INTERVAL_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                Every {opt} miles
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="field-group">
        <label className="field-label" htmlFor="weight-input">
          <span>Load weight (lbs)</span>
          <span className="coord-hint">Wind rules &gt;30k / &gt;40k lbs</span>
        </label>
        <input
          id="weight-input"
          type="number"
          min="0"
          max="200000"
          step="500"
          className="text-input"
          value={loadWeight}
          onChange={(e) => setLoadWeight(e.target.value)}
          required
        />
        <div className="pill-group">
          {LOAD_PRESETS.map((wt) => (
            <button
              key={wt}
              type="button"
              className={`pill-btn ${Number(loadWeight) === wt ? 'active' : ''}`}
              onClick={() => setLoadWeight(wt)}
            >
              {(wt / 1000).toFixed(0)}k lbs
            </button>
          ))}
        </div>
      </div>

      <label className="demo-checkbox-row">
        <input
          type="checkbox"
          checked={useDemoWeather}
          onChange={(e) => setUseDemoWeather(e.target.checked)}
        />
        <span>Use simulated weather (demo)</span>
      </label>

      <button type="submit" className="submit-btn" disabled={loading}>
        {loading ? 'Analyzing weather & routes...' : 'Analyze 3 Routes'}
      </button>
    </form>
  )
}
