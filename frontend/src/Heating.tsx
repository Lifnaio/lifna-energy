import { useEffect, useState, type ReactNode } from 'react'
import { RouteLink } from './routing'
import { Disclosure } from './Disclosure'
import { useWidth } from './Usage'

// Heat pump data from connected plugins (Vaillant today), via /api/v1/heating.

type Pricing = { reason: string; message: string; rates_through?: string | null }
type Value = { value: number; observed_at: string; stale: boolean } | null
type Seasonal = { scop: number | null; electric_kwh: number; heat_kwh: number; since: string; days: number; complete: boolean; modes: { mode: string; scop: number | null; electric_kwh: number; heat_kwh: number }[] }
type Day = { date: string; electric_kwh: number | null; heat_kwh: number | null; cop: number | null; cost_gbp: number | null; unpriced_kwh: number; modes: { mode: string; electric_kwh: number; heat_kwh: number }[] }
export type HeatingSummary = { connected: false } | {
  connected: true; zones: { name: string; temperature_c?: number; target_c?: number; observed_at: string; stale: boolean }[]
  outdoor: Value; flow: Value; hot_water: { temperature: Value; target: Value }; power_w: number | null; days: Day[]; energy_through: string | null; pricing?: Pricing | null; seasonal?: Seasonal | null
  temperatures?: Temperatures
}
export type TempPoint = { at: string; inside?: number; target?: number; outdoor?: number }
type Temperatures = { from: string; to: string; points: TempPoint[] }
type PeriodCosts = { connected: false } | { connected: true; electric_kwh: number; heat_kwh: number; cop: number | null; cost_gbp: number | null; unpriced_kwh: number; average_pence: number | null; modes: { mode: string; electric_kwh: number; heat_kwh: number; cost_gbp: number }[]; energy_through: string; pricing?: Pricing | null }

const money = (value: number) => new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(value)
const temp = (value: number | undefined | null) => typeof value === 'number' ? `${value.toFixed(1)}°C` : '—'
const kwh = (value: number | null) => value === null ? '—' : `${value.toFixed(1)} kWh`
const clock = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
const weekday = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' })
export function costText(cost: number | null, unpriced: number) {
  if (cost === null) return unpriced > 0 ? 'No rates yet' : '—'
  return unpriced > 0 ? `${money(cost)} + ${unpriced.toFixed(1)} kWh unpriced` : money(cost)
}

function useJson<T>(path: string) {
  const [data, setData] = useState<T | null>(null); const [error, setError] = useState('')
  useEffect(() => {
    let active = true; setError('')
    fetch(path).then(async response => { if (!response.ok) throw new Error(); return response.json() })
      .then(value => { if (active) setData(value) }).catch(() => { if (active) setError('Could not load heat pump data. Try again shortly.') })
    return () => { active = false }
  }, [path])
  return { data, error }
}

export function SeasonalCop({ seasonal }: { seasonal: Seasonal }) {
  const since = new Date(seasonal.since).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  return <section className="card hp-scop" aria-label="Seasonal efficiency">
    <h3>Seasonal efficiency (SCOP)</h3>
    <div className="hp-tiles">
      <Tile label={seasonal.complete ? 'SCOP, last 12 months' : `SCOP so far (${seasonal.days} ${seasonal.days === 1 ? 'day' : 'days'})`} value={seasonal.scop === null ? '—' : seasonal.scop.toFixed(2)} detail={`${seasonal.heat_kwh.toFixed(0)} kWh of heat from ${seasonal.electric_kwh.toFixed(0)} kWh of electricity`} />
      {seasonal.modes.filter(mode => mode.mode !== 'Other').map(mode => <Tile key={mode.mode} label={mode.mode} value={mode.scop === null ? '—' : mode.scop.toFixed(2)} detail={`${mode.heat_kwh.toFixed(0)} kWh heat, ${mode.electric_kwh.toFixed(0)} kWh used`} />)}
    </div>
    <small>{seasonal.complete
      ? 'Heat delivered divided by electricity used over the last 12 months.'
      : `Still building up: this covers ${since} to now, not a full year yet. Until it covers every season it can read lower or higher than the true seasonal figure.`} Heat figures are Vaillant's own estimates.</small>
  </section>
}

function Tile({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return <div className="hp-tile"><span>{label}</span><strong>{value}</strong>{detail && <small>{detail}</small>}</div>
}

export function comfortState(inside?: number, target?: number, band = 0.5) {
  if (inside === undefined || target === undefined) return { key: 'unknown', label: 'No target set', short: 'No target' }
  if (inside < target - band) return { key: 'cool', label: `${(target - inside).toFixed(1)}° below target`, short: `${(target - inside).toFixed(1)}° cool` }
  if (inside > target + band) return { key: 'warm', label: `${(inside - target).toFixed(1)}° above target`, short: `${(inside - target).toFixed(1)}° warm` }
  return { key: 'comfortable', label: 'Comfortable', short: 'Comfortable' }
}

type ComfortTarget = { target_c: number; band_c: number }
/** The comfort target the person set on this page; the Vaillant setpoints are kept high on purpose, so they are not the goal. */
function useComfortTarget() {
  const [target, setTarget] = useState<ComfortTarget | null>(null)
  useEffect(() => {
    let active = true
    const take = (value: unknown) => { const v = value as Partial<ComfortTarget> | null; if (active && v && typeof v.target_c === 'number') setTarget({ target_c: v.target_c, band_c: typeof v.band_c === 'number' ? v.band_c : 0.5 }) }
    fetch('/api/v1/comfort/settings').then(response => response.ok ? response.json() : null).then(take).catch(() => undefined)
    const saved = (event: Event) => take((event as CustomEvent).detail)
    window.addEventListener('lifna:comfort-saved', saved)
    return () => { active = false; window.removeEventListener('lifna:comfort-saved', saved) }
  }, [])
  return target
}

/** Arc from 14° to 26° with the inside temperature as the fill and a tick at the target. */
function ComfortDial({ inside, target, state }: { inside?: number; target?: number; state: string }) {
  const low = 14, high = 26, r = 64, c = 80, sweep = 240, startAngle = 150
  const angle = (t: number) => startAngle + (Math.min(high, Math.max(low, t)) - low) / (high - low) * sweep
  const point = (deg: number, radius = r) => [c + radius * Math.cos(deg * Math.PI / 180), c + radius * Math.sin(deg * Math.PI / 180)]
  const arc = (from: number, to: number) => { const [x1, y1] = point(from), [x2, y2] = point(to); return `M${x1},${y1} A${r},${r} 0 ${to - from > 180 ? 1 : 0} 1 ${x2},${y2}` }
  const [tx1, ty1] = point(angle(target ?? low), r - 11), [tx2, ty2] = point(angle(target ?? low), r + 11)
  return <svg className={`comfort-dial state-${state}`} viewBox="0 0 160 136" role="img" aria-label={`Inside ${temp(inside)}${target !== undefined ? `, target ${temp(target)}` : ''}`}>
    <path d={arc(startAngle, startAngle + sweep)} className="dial-track" />
    {inside !== undefined && <path d={arc(startAngle, angle(inside))} className="dial-fill" />}
    {target !== undefined && <line x1={tx1} y1={ty1} x2={tx2} y2={ty2} className="dial-target" />}
    <text x={c} y={c + 2} textAnchor="middle" className="dial-value">{inside === undefined ? '—' : `${inside.toFixed(1)}°`}</text>
    <text x={c} y={c + 24} textAnchor="middle" className="dial-label">{target === undefined ? 'inside' : `target ${target.toFixed(1)}°`}</text>
  </svg>
}

export function TemperatureChart({ data, comfort }: { data: Temperatures; comfort?: ComfortTarget | null }) {
  const [ref, width] = useWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const points = data.points
  const values = [...points.flatMap(p => [p.inside, p.target, p.outdoor]), ...(comfort ? [comfort.target_c - comfort.band_c, comfort.target_c + comfort.band_c] : [])].filter((v): v is number => typeof v === 'number')
  if (points.length < 2 || !values.length) return <p className="chart-note">The temperature chart appears once a few readings have arrived.</p>
  const height = width < 500 ? 180 : 220, left = 34, right = 8, top = 10, bottom = 24
  const low = Math.floor(Math.min(...values) / 5) * 5, high = Math.ceil(Math.max(...values) / 5) * 5 || 5
  const start = Date.parse(data.from), span = Date.parse(data.to) - start
  const x = (at: string) => left + (Date.parse(at) - start) / span * (width - left - right)
  const y = (t: number) => top + (high - t) / (high - low || 1) * (height - top - bottom)
  const line = (key: 'inside' | 'target' | 'outdoor', step = false) => {
    let d = '', last: TempPoint | null = null
    for (const p of points) {
      const v = p[key]; if (typeof v !== 'number') continue
      const gap = !last || Date.parse(p.at) - Date.parse(last.at) > 60 * 60000
      d += gap ? `M${x(p.at)},${y(v)}` : step ? `H${x(p.at)}V${y(v)}` : `L${x(p.at)},${y(v)}`
      last = p
    }
    return d
  }
  const inside = line('inside')
  const firstInside = points.find(p => typeof p.inside === 'number'), lastInside = [...points].reverse().find(p => typeof p.inside === 'number')
  const area = inside && firstInside && lastInside ? `${inside}L${x(lastInside.at)},${height - bottom}L${x(firstInside.at)},${height - bottom}Z` : ''
  const ticks = Array.from({ length: (high - low) / 5 + 1 }, (_, i) => low + i * 5)
  const hours = Array.from({ length: 5 }, (_, i) => new Date(start + span * i / 4))
  const shown = hover === null ? null : points[hover]
  const pick = (clientX: number, box: DOMRect) => {
    const at = start + (clientX - box.left - left) / (box.width - left - right) * span
    let best = 0
    points.forEach((p, i) => { if (Math.abs(Date.parse(p.at) - at) < Math.abs(Date.parse(points[best].at) - at)) best = i })
    setHover(best)
  }
  return <div className="temp-chart" ref={ref}>
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Inside, Vaillant setpoint and outdoor temperature over the last 24 hours${comfort ? `, with your ${temp(comfort.target_c)} comfort target shaded` : ''}`}
      onMouseMove={e => pick(e.clientX, e.currentTarget.getBoundingClientRect())} onMouseLeave={() => setHover(null)}
      onTouchStart={e => pick(e.touches[0].clientX, e.currentTarget.getBoundingClientRect())}>
      <defs><linearGradient id="inside-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="var(--chart-accent)" stopOpacity=".18" /><stop offset="1" stopColor="var(--chart-accent)" stopOpacity="0" /></linearGradient></defs>
      {ticks.map(t => <g key={t}><line className="grid" x1={left} x2={width - right} y1={y(t)} y2={y(t)} /><text className="tick" x={left - 8} y={y(t) + 4} textAnchor="end">{t}°</text></g>)}
      {hours.map((h, i) => <text key={i} className="tick" x={left + (width - left - right) * i / 4} y={height - 6} textAnchor={i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}>{h.toLocaleTimeString('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit' })}</text>)}
      {area && <path d={area} fill="url(#inside-fill)" />}
      {comfort && <rect className="comfort-band" x={left} width={width - left - right} y={y(comfort.target_c + comfort.band_c)} height={y(comfort.target_c - comfort.band_c) - y(comfort.target_c + comfort.band_c)} rx="3" />}
      <path d={line('outdoor')} className="line-outdoor" />
      <path d={line('target', true)} className="line-target" />
      <path d={inside} className="line-inside" />
      {shown && <g><line className="cursor" x1={x(shown.at)} x2={x(shown.at)} y1={top} y2={height - bottom} />
        {typeof shown.inside === 'number' && <circle cx={x(shown.at)} cy={y(shown.inside)} r="4.5" className="dot-inside" />}
        {typeof shown.outdoor === 'number' && <circle cx={x(shown.at)} cy={y(shown.outdoor)} r="4" className="dot-outdoor" />}</g>}
    </svg>
    {shown && <div className="usage-tooltip temp-tooltip" role="status" style={{ left: Math.min(Math.max(x(shown.at), 80), width - 80), top: 0 }}>
      <b>{clock(shown.at)}</b>
      {typeof shown.inside === 'number' && <span><i className="swatch sw-inside" />Inside<em>{temp(shown.inside)}</em></span>}
      {typeof shown.target === 'number' && <span><i className="swatch sw-target" />Vaillant setpoint<em>{temp(shown.target)}</em></span>}
      {typeof shown.outdoor === 'number' && <span><i className="swatch sw-outdoor" />Outdoor<em>{temp(shown.outdoor)}</em></span>}
    </div>}
    <ul className="usage-legend"><li><i className="swatch sw-inside" />Inside</li>{comfort && <li><i className="swatch sw-comfort" />Your comfort target</li>}<li><i className="swatch sw-target" />Vaillant setpoint</li><li><i className="swatch sw-outdoor" />Outdoor</li></ul>
  </div>
}

function WeekBars({ days }: { days: Day[] }) {
  const shown = [...days].reverse()
  const max = Math.max(0.01, ...shown.map(d => d.cost_gbp ?? 0))
  return <div className="week-bars" role="list">{shown.map(day => <div key={day.date} role="listitem" className="week-bar" aria-label={`${weekday(day.date)}: ${day.electric_kwh === null ? 'no data' : `${costText(day.cost_gbp, day.unpriced_kwh)}, COP ${day.cop?.toFixed(1) ?? 'unknown'}`}`}>
    <span className="week-value">{day.cost_gbp === null ? '—' : money(day.cost_gbp)}</span>
    <span className="week-track"><i style={{ height: `${Math.max(day.cost_gbp ? 4 : 0, (day.cost_gbp ?? 0) / max * 100)}%` }} /></span>
    <span className="week-day">{new Date(day.date + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short' })}</span>
    <span className="week-cop">{day.cop === null ? '—' : `COP ${day.cop.toFixed(1)}`}</span>
  </div>)}</div>
}

export function HeatPumpPanel({ fallback }: { fallback: ReactNode }) {
  const { data, error } = useJson<HeatingSummary>('/api/v1/heating')
  const comfort = useComfortTarget()
  if (error) return <section className="card"><p role="alert">{error}</p></section>
  if (!data) return <section className="card"><p role="status">Loading heat pump data…</p></section>
  if (!data.connected) return fallback
  const today = data.days[0]
  const stale = [data.outdoor, data.flow, data.hot_water.temperature, ...data.zones].some(item => item?.stale)
  const rooms = data.zones.filter(zone => typeof zone.temperature_c === 'number')
  const avg = (values: number[]) => values.length ? values.reduce((a, b) => a + b, 0) / values.length : undefined
  const inside = avg(rooms.map(zone => zone.temperature_c!))
  const vaillantTarget = avg(rooms.filter(zone => typeof zone.target_c === 'number').map(zone => zone.target_c!))
  const target = comfort?.target_c ?? vaillantTarget, band = comfort?.band_c ?? 0.5
  const state = comfortState(inside, target, band)
  const running = data.power_w !== null && data.power_w >= 50
  const week = data.days.filter(day => day.electric_kwh !== null)
  const weekElectric = week.reduce((sum, day) => sum + (day.electric_kwh ?? 0), 0), weekHeat = week.reduce((sum, day) => sum + (day.heat_kwh ?? 0), 0)
  const weekCost = week.reduce((sum, day) => sum + (day.cost_gbp ?? 0), 0)
  const weekCop = weekElectric >= 0.1 ? weekHeat / weekElectric : null
  return <>
    <section className={`card comfort-hero state-${state.key}`} aria-label="Heat pump now">
      <div className="comfort-main">
        <ComfortDial inside={inside} target={target} state={state.key} />
        <div className="comfort-copy">
          <span className={`comfort-state state-${state.key}`}>{state.label}</span>
          <span className={`hp-status ${running ? 'running' : 'idle'}`}>{running ? `Heat pump running · ${data.power_w} W` : 'Heat pump idle'}</span>
          <dl className="comfort-facts">
            <div><dt>Outdoor</dt><dd>{temp(data.outdoor?.value)}</dd></div>
            <div><dt>Hot water</dt><dd>{temp(data.hot_water.temperature?.value)}{data.hot_water.target && <small>Target {temp(data.hot_water.target.value)}</small>}</dd></div>
            <div><dt>Flow</dt><dd>{temp(data.flow?.value)}</dd></div>
          </dl>
        </div>
      </div>
      {rooms.length > 0 && <ul className="room-list">{rooms.map(zone => {
        const s = comfortState(zone.temperature_c, comfort?.target_c ?? zone.target_c, band)
        return <li key={zone.name} className={`state-${s.key}`}>
          <span className="room-head"><b>{zone.name}</b><span className="room-chip"><i aria-hidden="true" />{s.short}</span></span>
          <span className="room-temp">{temp(zone.temperature_c)}</span>
          {zone.target_c !== undefined && <small>Vaillant setpoint {temp(zone.target_c)}</small>}</li>
      })}</ul>}
      <small className="hp-foot">{stale ? 'Some values are more than an hour old; Vaillant may be unreachable.' : `From Vaillant, updated every 15 minutes${data.outdoor ? `, last at ${clock(data.outdoor.observed_at)}` : ''}.`} Monitoring only: lifnaEnergy doesn’t change your heating.</small>
    </section>
    {data.temperatures && <section className="card" aria-label="Temperature through the day">
      <h3>Last 24 hours</h3>
      <TemperatureChart data={data.temperatures} comfort={comfort} />
    </section>}
    <section className="card hp-today" aria-label="Heat pump today">
      <h3>Today</h3>
      <div className="hp-tiles">
        <Tile label="Cost" value={costText(today.cost_gbp, today.unpriced_kwh)} detail={today.unpriced_kwh > 0 && data.pricing ? data.pricing.message : 'At your Octopus rates'} />
        <Tile label="Efficiency (COP)" value={today.cop === null ? '—' : today.cop.toFixed(1)} detail={today.cop === null ? undefined : `${today.cop.toFixed(1)} kWh of heat per kWh used`} />
        <Tile label="Electricity used" value={kwh(today.electric_kwh)} />
        <Tile label="Heat delivered" value={kwh(today.heat_kwh)} />
      </div>
      {today.modes.length > 0 && <div className="mode-chips">{today.modes.map(mode => <span key={mode.mode} className="today-chip"><small>{mode.mode}</small><b>{mode.electric_kwh.toFixed(1)} kWh</b></span>)}</div>}
      <small>Vaillant reports energy hourly and a few hours behind{data.energy_through ? `; figures run to ${clock(data.energy_through)}` : ''}. Efficiency and heat are Vaillant’s own estimates.</small>
    </section>
    <section className="card hp-week" aria-label="Heat pump last 7 days">
      <div className="hp-week-head"><h3>Last 7 days</h3>{week.length > 0 && <p><b>{money(weekCost)}</b> · COP {weekCop === null ? '—' : weekCop.toFixed(1)} · {weekElectric.toFixed(0)} kWh used</p>}</div>
      <WeekBars days={data.days} />
      <Disclosure title="See the table" hint="Electricity, heat, COP and cost for each day."><table className="plugin-readings hp-days"><thead><tr><th scope="col">Day</th><th scope="col">Electricity</th><th scope="col">Heat</th><th scope="col">COP</th><th scope="col">Cost</th></tr></thead>
        <tbody>{data.days.map(day => <tr key={day.date}><th scope="row">{weekday(day.date)}</th><td>{kwh(day.electric_kwh)}</td><td>{kwh(day.heat_kwh)}</td><td>{day.cop === null ? '—' : day.cop.toFixed(1)}</td><td>{day.electric_kwh === null ? '—' : costText(day.cost_gbp, day.unpriced_kwh)}</td></tr>)}</tbody>
      </table></Disclosure>
      <small>Days before the heat pump was connected show —. <RouteLink href="/costs">Heat pump cost by period on Costs →</RouteLink></small>
    </section>
    {data.seasonal && <SeasonalCop seasonal={data.seasonal} />}
  </>
}

export function HeatPumpCosts({ period, date, start, importGbp }: { period: string; date: string; start?: string; importGbp?: number | null }) {
  const params = new URLSearchParams({ period, date, ...(period === 'custom' && start ? { start } : {}) })
  const { data } = useJson<PeriodCosts>('/api/v1/heating/costs?' + params)
  if (!data || !data.connected) return null
  const share = data.cost_gbp !== null && importGbp ? Math.round((data.cost_gbp / importGbp) * 100) : null
  return <section className="card hp-costs" aria-label="Heat pump cost">
    <h3>Heat pump</h3>
    <div className="hp-tiles">
      <Tile label="Cost" value={costText(data.cost_gbp, data.unpriced_kwh)} detail={share !== null && share <= 100 ? `About ${share}% of your import cost` : undefined} />
      <Tile label="Electricity used" value={kwh(data.electric_kwh)} detail={data.average_pence !== null ? `Average ${data.average_pence.toFixed(1)}p/kWh` : undefined} />
      <Tile label="Heat delivered" value={kwh(data.heat_kwh)} />
      <Tile label="Efficiency (COP)" value={data.cop === null ? '—' : data.cop.toFixed(1)} />
    </div>
    {data.pricing && <p role="note">{data.pricing.message}</p>}
    {data.modes.length > 1 && <p>{data.modes.map(mode => `${mode.mode}: ${money(mode.cost_gbp)} (${mode.electric_kwh.toFixed(1)} kWh)`).join(' · ')}</p>}
    <small>Vaillant's hourly electricity use priced at your Octopus import rate for each half-hour, assuming even use within the hour. An estimate, included in your import cost above, not added to it. Vaillant data runs to {clock(data.energy_through)}.</small>
  </section>
}
