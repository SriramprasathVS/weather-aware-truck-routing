import { useEffect, useRef, useState } from 'react'

const MONTHS_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const MONTHS_LONG = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
]
const WEEKDAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']
const CLOCK_HOURS = [12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]
const CLOCK_MINUTES = [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55]

function parseLocalIso(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value || '')
  let year
  let month
  let day
  let hour24
  let minute

  if (match) {
    year = Number(match[1])
    month = Number(match[2]) - 1
    day = Number(match[3])
    hour24 = Number(match[4])
    minute = Number(match[5])
  } else {
    const fallback = new Date(Date.now() + 60 * 60 * 1000)
    year = fallback.getFullYear()
    month = fallback.getMonth()
    day = fallback.getDate()
    hour24 = fallback.getHours()
    minute = 0
  }

  const period = hour24 >= 12 ? 'PM' : 'AM'
  const hour12 = hour24 % 12 === 0 ? 12 : hour24 % 12
  return { year, month, day, hour12, minute, period }
}

function formatTriggerLabel(value) {
  const { year, month, day, hour12, minute, period } = parseLocalIso(value)
  const hh = String(hour12).padStart(2, '0')
  const mm = String(minute).padStart(2, '0')
  return `${MONTHS_SHORT[month]} ${day}, ${year} ${hh}:${mm} ${period}`
}

function toLocalIsoString({ year, month, day, hour12, minute, period }) {
  let hour24 = hour12 % 12
  if (period === 'PM') hour24 += 12
  const pad = (n) => String(n).padStart(2, '0')
  return `${year}-${pad(month + 1)}-${pad(day)}T${pad(hour24)}:${pad(minute)}`
}

export default function DateTimeClockPicker({ id, value, onChange }) {
  const containerRef = useRef(null)
  const [open, setOpen] = useState(false)
  const [step, setStep] = useState('date')
  const [clockMode, setClockMode] = useState('hour')
  const [draft, setDraft] = useState(() => parseLocalIso(value))
  const [viewYear, setViewYear] = useState(() => parseLocalIso(value).year)
  const [viewMonth, setViewMonth] = useState(() => parseLocalIso(value).month)

  useEffect(() => {
    if (!open) return

    const handleOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false)
      }
    }
    const handleKey = (e) => {
      if (e.key === 'Escape') {
        setOpen(false)
      }
    }

    document.addEventListener('mousedown', handleOutside)
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('mousedown', handleOutside)
      document.removeEventListener('keydown', handleKey)
    }
  }, [open])

  const openPopover = () => {
    if (open) {
      setOpen(false)
      return
    }
    const parsed = parseLocalIso(value)
    setDraft(parsed)
    setViewYear(parsed.year)
    setViewMonth(parsed.month)
    setStep('date')
    setClockMode('hour')
    setOpen(true)
  }

  const shiftMonth = (delta) => {
    let nextMonth = viewMonth + delta
    let nextYear = viewYear
    if (nextMonth < 0) {
      nextMonth = 11
      nextYear -= 1
    } else if (nextMonth > 11) {
      nextMonth = 0
      nextYear += 1
    }
    setViewMonth(nextMonth)
    setViewYear(nextYear)
  }

  const handleToday = () => {
    const now = new Date()
    setViewYear(now.getFullYear())
    setViewMonth(now.getMonth())
    setDraft((prev) => ({
      ...prev,
      year: now.getFullYear(),
      month: now.getMonth(),
      day: now.getDate(),
    }))
  }

  const handleSelectDay = (day) => {
    setDraft((prev) => ({
      ...prev,
      year: viewYear,
      month: viewMonth,
      day,
    }))
    setClockMode('hour')
    setStep('time')
  }

  const handleApply = () => {
    onChange(toLocalIsoString(draft))
    setOpen(false)
  }

  const firstWeekday = new Date(viewYear, viewMonth, 1).getDay()
  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate()
  const calendarCells = []
  for (let i = 0; i < firstWeekday; i += 1) {
    calendarCells.push(null)
  }
  for (let d = 1; d <= daysInMonth; d += 1) {
    calendarCells.push(d)
  }

  const clockValues = clockMode === 'hour' ? CLOCK_HOURS : CLOCK_MINUTES
  const activeClockAngleDeg =
    clockMode === 'hour' ? (draft.hour12 % 12) * 30 - 90 : draft.minute * 6 - 90
  const activeAngleRad = (activeClockAngleDeg * Math.PI) / 180
  const handRadius = 74
  const handX = 100 + handRadius * Math.cos(activeAngleRad)
  const handY = 100 + handRadius * Math.sin(activeAngleRad)

  return (
    <div className="dtp-wrap" ref={containerRef}>
      <button
        id={id}
        type="button"
        className="dtp-trigger"
        onClick={openPopover}
        aria-expanded={open}
      >
        {formatTriggerLabel(value)}
      </button>

      {open && (
        <div className="dtp-popover" role="dialog" aria-label="Select departure date and time">
          {step === 'date' ? (
            <div>
              <div className="dtp-cal-header">
                <span className="dtp-cal-title">
                  {MONTHS_LONG[viewMonth]} {viewYear}
                </span>
                <div className="dtp-cal-nav">
                  <button type="button" className="dtp-btn" onClick={handleToday}>
                    Today
                  </button>
                  <button
                    type="button"
                    className="dtp-btn"
                    onClick={() => shiftMonth(-1)}
                    aria-label="Previous month"
                  >
                    &lt;
                  </button>
                  <button
                    type="button"
                    className="dtp-btn"
                    onClick={() => shiftMonth(1)}
                    aria-label="Next month"
                  >
                    &gt;
                  </button>
                </div>
              </div>

              <div className="dtp-weekdays">
                {WEEKDAYS.map((wd) => (
                  <div key={wd} className="dtp-weekday">
                    {wd}
                  </div>
                ))}
              </div>

              <div className="dtp-days">
                {calendarCells.map((day, idx) => {
                  if (!day) {
                    return <div key={`empty-${idx}`} />
                  }
                  const isSelected =
                    draft.year === viewYear && draft.month === viewMonth && draft.day === day
                  return (
                    <button
                      key={day}
                      type="button"
                      className={`dtp-day ${isSelected ? 'active' : ''}`}
                      onClick={() => handleSelectDay(day)}
                    >
                      {day}
                    </button>
                  )
                })}
              </div>
            </div>
          ) : (
            <div>
              <div className="dtp-time-header">
                <button
                  type="button"
                  className="dtp-btn"
                  onClick={() => setStep('date')}
                >
                  {MONTHS_SHORT[draft.month]} {draft.day}, {draft.year}
                </button>

                <div className="dtp-digits">
                  <button
                    type="button"
                    className={`dtp-digit-btn ${clockMode === 'hour' ? 'active' : ''}`}
                    onClick={() => setClockMode('hour')}
                  >
                    {String(draft.hour12).padStart(2, '0')}
                  </button>
                  <span className="dtp-colon">:</span>
                  <button
                    type="button"
                    className={`dtp-digit-btn ${clockMode === 'minute' ? 'active' : ''}`}
                    onClick={() => setClockMode('minute')}
                  >
                    {String(draft.minute).padStart(2, '0')}
                  </button>
                </div>

                <div className="dtp-period-group">
                  {['AM', 'PM'].map((p) => (
                    <button
                      key={p}
                      type="button"
                      className={`dtp-btn ${draft.period === p ? 'active' : ''}`}
                      onClick={() => setDraft((prev) => ({ ...prev, period: p }))}
                    >
                      {p}
                    </button>
                  ))}
                </div>
              </div>

              <div className="dtp-clock-face">
                <svg className="dtp-clock-svg" width="200" height="200" viewBox="0 0 200 200">
                  <line x1="100" y1="100" x2={handX} y2={handY} stroke="#111" strokeWidth="2" />
                </svg>
                {clockValues.map((val, idx) => {
                  const angleRad = ((idx * 30 - 90) * Math.PI) / 180
                  const x = 100 + handRadius * Math.cos(angleRad)
                  const y = 100 + handRadius * Math.sin(angleRad)
                  const isSelected =
                    clockMode === 'hour' ? draft.hour12 === val : draft.minute === val
                  const label = clockMode === 'hour' ? String(val) : String(val).padStart(2, '0')

                  return (
                    <button
                      key={val}
                      type="button"
                      className={`dtp-clock-num ${isSelected ? 'active' : ''}`}
                      style={{ left: `${x}px`, top: `${y}px` }}
                      onClick={() => {
                        if (clockMode === 'hour') {
                          setDraft((prev) => ({ ...prev, hour12: val }))
                          setClockMode('minute')
                        } else {
                          setDraft((prev) => ({ ...prev, minute: val }))
                        }
                      }}
                    >
                      {label}
                    </button>
                  )
                })}
              </div>
            </div>
          )}

          <div className="dtp-footer">
            <button type="button" className="dtp-btn" onClick={() => setOpen(false)}>
              Cancel
            </button>
            <button type="button" className="dtp-btn active" onClick={handleApply}>
              Apply
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

