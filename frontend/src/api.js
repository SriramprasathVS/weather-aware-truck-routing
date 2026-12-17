const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '')
const GEOCODE_URL = 'https://geocoding-api.open-meteo.com/v1/search'

export async function searchLocations(query, signal) {
  const trimmed = (query || '').trim()
  if (trimmed.length < 2) return []

  const url = `${GEOCODE_URL}?name=${encodeURIComponent(trimmed)}&count=6&language=en&format=json`
  const resp = await fetch(url, { signal })
  if (!resp.ok) {
    throw new Error(`Geocoding failed (${resp.status})`)
  }
  const data = await resp.json()
  const results = Array.isArray(data.results) ? data.results : []

  return results.map((item) => {
    const parts = [item.name]
    if (item.admin1) parts.push(item.admin1)
    if (item.country_code) parts.push(item.country_code)
    return {
      id: `${item.id || `${item.latitude},${item.longitude}`}`,
      name: parts.join(', '),
      lat: Number(item.latitude),
      lng: Number(item.longitude),
    }
  })
}

export async function analyzeRoutes(payload) {
  const resp = await fetch(`${API_BASE}/api/analyze/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })

  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    const msg = data.error || `Route analysis failed (${resp.status})`
    throw new Error(msg)
  }
  return data
}

export async function checkHealth() {
  const resp = await fetch(`${API_BASE}/api/health/`)
  if (!resp.ok) throw new Error('Backend unreachable')
  return resp.json()
}

