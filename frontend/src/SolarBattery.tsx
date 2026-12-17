import { useEffect, useState } from 'react'
import { readData, RouteLink } from './routing'
import { LiveEnergy } from './LiveEnergy'

// Live solar, battery, grid and home use from GivEnergy (read locally, or copied
// from Home Assistant). When GivEnergy is live it leads the Home page; otherwise
// the Octopus Home Mini card does.

export type SolarBatteryData = { connected: false } | { connected: true; observed_at: string; stale: boolean; values: Record<string, number> }

/** GivEnergy readings newer than this lead the Home page (GivTCP is read every minute). */
export const LIVE_FOR_MS = 10 * 60 * 1000
const QUIET_W = 20

const power = (watts?: number) => watts === undefined ? '—' : Math.abs(watts) >= 1000 ? `${(Math.abs(watts) / 1000).toFixed(2)} kW` : `${Math.round(Math.abs(watts))} W`
const energy = (kwh?: number) => kwh === undefined ? '—' : `${kwh.toFixed(1)} kWh`

export function batteryText(watts?: number) {
  if (watts === undefined) return 'Unavailable'
  if (Math.abs(watts) < QUIET_W) return 'Idle'
  return watts > 0 ? `Discharging ${power(watts)}` : `Charging ${power(watts)}`
}

export function gridText(watts?: number) {
  if (watts === undefined) return 'Unavailable'
  if (Math.abs(watts) < QUIET_W) return 'No grid flow'
  return watts > 0 ? `Importing ${power(watts)}` : `Exporting ${power(watts)}`
}

export function isLive(data: SolarBatteryData | null, now = Date.now()) {
  return !!data && data.connected && now - Date.parse(data.observed_at) <= LIVE_FOR_MS
}

type Node = { x: number; y: number; label: string; colour: string }
const NODES: Record<'solar' | 'battery' | 'grid' | 'home', Node> = {
  solar: { x: 180, y: 42, label: 'Solar', colour: '#d97706' },
  battery: { x: 62, y: 178, label: 'Battery', colour: '#4f46e5' },
  grid: { x: 298, y: 178, label: 'Grid', colour: '#dc2626' },
  home: { x: 180, y: 128, label: 'Home', colour: '#0f766e' },
}

/** One line between a source and the home; the arrow shows which way power moves. */
function Flow({ from, watts, towardHome }: { from: keyof typeof NODES; watts?: number; towardHome: boolean }) {
  const a = NODES[from], b = NODES.home
  const active = watts !== undefined && Math.abs(watts) >= QUIET_W
  const [start, end] = towardHome ? [a, b] : [b, a]
  // Stop short of the circles so the arrow head is visible.
  const dx = end.x - start.x, dy = end.y - start.y, length = Math.hypot(dx, dy), r = 30
  const x1 = start.x + dx / length * r, y1 = start.y + dy / length * r, x2 = end.x - dx / length * (r + 4), y2 = end.y - dy / length * (r + 4)
  return <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={active ? a.colour : '#cbd5e1'} strokeWidth={active ? 3 : 2}
    strokeDasharray={active ? undefined : '4 4'} markerEnd={active ? `url(#arrow-${from})` : undefined}
    className={active ? 'energy-flow-line active' : 'energy-flow-line'} />
}

export function EnergyFlow({ values }: { values: Record<string, number> }) {
  const v = values
  const bubble = (key: keyof typeof NODES, text: string) => {
    const n = NODES[key]
    return <g key={key}><circle cx={n.x} cy={n.y} r="30" fill="#fff" stroke={n.colour} strokeWidth="2.5" />
      <text x={n.x} y={n.y - 3} textAnchor="middle" className="energy-flow-label">{n.label}</text>
      <text x={n.x} y={n.y + 13} textAnchor="middle" className="energy-flow-value">{text}</text></g>
  }
  return <svg className="energy-flow" viewBox="0 0 360 220" role="img"
    aria-label={`Solar ${power(v.solar_power_w)}, battery ${batteryText(v.battery_power_w).toLowerCase()}, grid ${gridText(v.grid_power_w).toLowerCase()}, home using ${power(v.home_power_w)}`}>
    <defs>{(['solar', 'battery', 'grid'] as const).map(key => <marker key={key} id={`arrow-${key}`} viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill={NODES[key].colour} /></marker>)}</defs>
    <Flow from="solar" watts={v.solar_power_w} towardHome />
    <Flow from="battery" watts={v.battery_power_w} towardHome={(v.battery_power_w ?? 0) > 0} />
    <Flow from="grid" watts={v.grid_power_w} towardHome={(v.grid_power_w ?? 0) > 0} />
    {bubble('solar', power(v.solar_power_w))}
    {bubble('battery', v.battery_soc_pct === undefined ? power(v.battery_power_w) : `${Math.round(v.battery_soc_pct)}%`)}
    {bubble('grid', power(v.grid_power_w))}
    {bubble('home', power(v.home_power_w))}
  </svg>
}

export function SolarBatteryView({ data, now = Date.now() }: { data: SolarBatteryData; now?: number }) {
  if (!data.connected) return <section className="card"><h3>Solar and battery</h3><p>Connect GivEnergy to see solar, battery and grid here. On a cloud install, pair lifnaEnergy in Home Assistant under <RouteLink href="/settings">Settings</RouteLink>.</p></section>
  const v = data.values
  const live = isLive(data, now)
  const at = new Date(data.observed_at).toLocaleTimeString('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit' })
  const importing = (v.grid_power_w ?? 0) >= QUIET_W ? v.grid_power_w : 0
  const exporting = (v.grid_power_w ?? 0) <= -QUIET_W ? -v.grid_power_w : 0
  return <section className="card live-energy solar-battery" aria-label="Live energy from GivEnergy">
    <div className="chart-heading"><div><h3>Live energy <span className={'system-status ' + (live ? 'connection-ok' : '')}>{live ? 'Live' : 'Stale'}</span></h3><p>GivEnergy inverter · solar, battery, grid and home</p></div></div>
    <div className="energy-now">
      <EnergyFlow values={v} />
      <div className="live-flow-metrics energy-tiles">
        <div className="grid-import"><span>↓ Grid import</span><strong>{v.grid_power_w === undefined ? '—' : power(importing)}</strong></div>
        <div className="grid-export"><span>↑ Grid export</span><strong>{v.grid_power_w === undefined ? '—' : power(exporting)}</strong></div>
        <div className="solar-now"><span>☀ Solar</span><strong>{power(v.solar_power_w)}</strong></div>
        <div className="battery-now"><span>Battery {v.battery_soc_pct === undefined ? '' : `${Math.round(v.battery_soc_pct)}%`}</span><strong className="flow-direction">{batteryText(v.battery_power_w)}</strong></div>
        <div className="home-now"><span>⌂ Home use</span><strong>{power(v.home_power_w)}</strong></div>
      </div>
    </div>
    {(v.solar_today_kwh !== undefined || v.import_today_kwh !== undefined) && <p className="live-today-totals">Today: solar {energy(v.solar_today_kwh)} · imported {energy(v.import_today_kwh)} · exported {energy(v.export_today_kwh)} · home used {energy(v.home_today_kwh)}{v.battery_charge_today_kwh !== undefined ? ` · battery charged ${energy(v.battery_charge_today_kwh)}, discharged ${energy(v.battery_discharge_today_kwh)}` : ''}</p>}
    <p className="chart-note">{live ? `From GivEnergy, last reading ${at}.` : `No new GivEnergy readings since ${at}.`} Monitoring only: lifnaEnergy does not change your battery.</p>
  </section>
}

type DayPoint = { at: string; solar_power_w?: number; home_power_w?: number; grid_power_w?: number; battery_power_w?: number; battery_soc_pct?: number }
export type DayData = { date: string; from: string; to: string; available: boolean; points: DayPoint[]; totals: Record<string, number>; first_date: string | null }

const SERIES = [
  { key: 'solar_power_w', label: 'Solar', colour: '#d97706' },
  { key: 'home_power_w', label: 'Home use', colour: '#0f766e' },
  { key: 'grid_power_w', label: 'Grid (+ import, − export)', colour: '#dc2626' },
  { key: 'battery_power_w', label: 'Battery (+ discharge, − charge)', colour: '#4f46e5' },
  { key: 'battery_soc_pct', label: 'Battery charge %', colour: '#94a3b8' },
] as const
type SeriesKey = typeof SERIES[number]['key']

const londonDay = (value: number | string) => new Date(value).toLocaleDateString('sv-SE', { timeZone: 'Europe/London' })
const shiftDay = (day: string, days: number) => { const d = new Date(day + 'T12:00:00Z'); d.setUTCDate(d.getUTCDate() + days); return d.toISOString().slice(0, 10) }
const clock = (value: string) => new Date(value).toLocaleTimeString('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit' })

export function DayEnergyView({ data, onDay, today }: { data: DayData; onDay: (day: string) => void; today: string }) {
  const [hidden, setHidden] = useState<Partial<Record<SeriesKey, boolean>>>({})
  const [active, setActive] = useState<number | null>(null)
  const start = Date.parse(data.from), span = Date.parse(data.to) - start
  const W = 760, H = 260, left = 52, right = 708, top = 16, bottom = 220
  const powers = data.points.flatMap(p => SERIES.filter(s => s.key !== 'battery_soc_pct' && !hidden[s.key]).map(s => p[s.key]).filter((v): v is number => v !== undefined))
  const high = Math.max(500, ...powers), low = Math.min(0, ...powers)
  const x = (at: string) => left + (Date.parse(at) - start) / span * (right - left)
  const y = (watts: number) => bottom - (watts - low) / (high - low) * (bottom - top)
  const ySoc = (pct: number) => bottom - pct / 100 * (bottom - top)
  // Break lines where readings stop for more than 15 minutes.
  const path = (key: SeriesKey) => {
    let d = '', last = 0
    for (const p of data.points) {
      const v = p[key]; if (v === undefined) continue
      const at = Date.parse(p.at), gap = at - last > 15 * 60000
      d += `${gap ? 'M' : 'L'}${x(p.at).toFixed(1)},${(key === 'battery_soc_pct' ? ySoc(v) : y(v)).toFixed(1)}`
      last = at
    }
    return d
  }
  const ticks = Array.from({ length: 5 }, (_, i) => low + (high - low) * i / 4)
  const point = active === null ? null : data.points[active]
  const t = data.totals
  const pick = (clientX: number, box: DOMRect) => {
    const svgX = (clientX - box.left) / box.width * W
    let best = -1, distance = Infinity
    data.points.forEach((p, i) => { const d = Math.abs(x(p.at) - svgX); if (d < distance) { distance = d; best = i } })
    setActive(best >= 0 ? best : null)
  }
  return <section className="card day-energy" aria-label="Energy through the day">
    <div className="chart-heading"><div><h3>Energy through the day</h3><p>GivEnergy readings in five-minute steps</p></div>
      <div className="day-nav">
        <button className="secondary-button step-button" aria-label="Previous day" disabled={!!data.first_date && data.date <= data.first_date} onClick={() => onDay(shiftDay(data.date, -1))}>‹</button>
        <input type="date" aria-label="Day" value={data.date} min={data.first_date ?? undefined} max={today} onChange={e => e.target.value && onDay(e.target.value)} />
        <button className="secondary-button step-button" aria-label="Next day" disabled={data.date >= today} onClick={() => onDay(shiftDay(data.date, 1))}>›</button>
      </div></div>
    <div className="energy-chart-controls">{SERIES.map(s => <label key={s.key}><input type="checkbox" checked={!hidden[s.key]} onChange={e => setHidden({ ...hidden, [s.key]: !e.target.checked })} /><span style={{ background: s.colour }} />{s.label}</label>)}</div>
    {!data.available ? <p>No GivEnergy readings for {new Date(data.date + 'T12:00:00Z').toLocaleDateString('en-GB', { dateStyle: 'long' })}.{data.first_date ? ` Readings start on ${new Date(data.first_date + 'T12:00:00Z').toLocaleDateString('en-GB', { dateStyle: 'long' })}.` : ''}</p> :
      <svg className="day-energy-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Solar, home use, grid and battery power through the day. Day totals are listed below the chart."
        onMouseMove={e => pick(e.clientX, e.currentTarget.getBoundingClientRect())} onMouseLeave={() => setActive(null)}>
        {ticks.map(v => <g key={v}><line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="#e2e5ec" /><text x={left - 6} y={y(v) + 4} textAnchor="end">{(v / 1000).toFixed(1)} kW</text></g>)}
        {!hidden.battery_soc_pct && [0, 50, 100].map(pct => <text key={pct} x={right + 6} y={ySoc(pct) + 4} className="soc-axis">{pct}%</text>)}
        <line x1={left} x2={right} y1={y(0)} y2={y(0)} stroke="#94a3b8" />
        {[0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => { const at = new Date(start + h * 3600000).toISOString(); return <text key={h} x={x(at)} y={H - 18} textAnchor="middle">{String(h % 24).padStart(2, '0')}:00</text> })}
        {SERIES.filter(s => !hidden[s.key]).map(s => <path key={s.key} d={path(s.key)} fill="none" stroke={s.colour} strokeWidth={s.key === 'battery_soc_pct' ? 1.5 : 2} strokeDasharray={s.key === 'battery_soc_pct' ? '4 3' : undefined} />)}
        {point && <line x1={x(point.at)} x2={x(point.at)} y1={top} y2={bottom} stroke="#64748b" strokeDasharray="2 2" />}
      </svg>}
    <p className="chart-note" aria-live="polite">{point ? `${clock(point.at)} · solar ${power(point.solar_power_w)} · home ${power(point.home_power_w)} · grid ${gridText(point.grid_power_w).toLowerCase()} · battery ${batteryText(point.battery_power_w).toLowerCase()}${point.battery_soc_pct !== undefined ? ` (${Math.round(point.battery_soc_pct)}%)` : ''}` : data.available ? 'Point at the chart to see the values at that time.' : ''}</p>
    {Object.keys(t).length > 0 && <div className="day-totals">
      <div><span>Solar</span><strong>{energy(t.solar_today_kwh)}</strong></div>
      <div><span>Home used</span><strong>{energy(t.home_today_kwh)}</strong></div>
      <div><span>Imported</span><strong>{energy(t.import_today_kwh)}</strong></div>
      <div><span>Exported</span><strong>{energy(t.export_today_kwh)}</strong></div>
      <div><span>Battery charged</span><strong>{energy(t.battery_charge_today_kwh)}</strong></div>
      <div><span>Battery discharged</span><strong>{energy(t.battery_discharge_today_kwh)}</strong></div>
    </div>}
    {Object.keys(t).length > 0 && <small>Totals are the inverter's own daily counters.</small>}
  </section>
}

export function DayEnergy() {
  const today = londonDay(Date.now())
  const [day, setDay] = useState(today)
  const [data, setData] = useState<DayData | null>(null)
  useEffect(() => {
    let active = true
    const load = () => readData('/api/v1/solar-battery/day?date=' + day).then(result => { if (active) setData(result) }).catch(() => undefined)
    void load()
    const timer = day === today ? window.setInterval(load, 60000) : undefined
    return () => { active = false; window.clearInterval(timer) }
  }, [day, today])
  return Array.isArray(data?.points) ? <DayEnergyView data={data!} onDay={setDay} today={today} /> : null
}

/** Octopus Home Mini card, opened on request so it does not poll while GivEnergy leads. */
function HomeMini({ historical }: { historical?: any }) {
  const [open, setOpen] = useState(false)
  return open ? <LiveEnergy historical={historical} /> :
    <button className="text-button home-mini-toggle" onClick={() => setOpen(true)}>Show Octopus Home Mini readings →</button>
}

function useSolarBattery() {
  const [data, setData] = useState<SolarBatteryData | null>(null)
  const [loaded, setLoaded] = useState(false)
  useEffect(() => {
    let active = true
    const load = () => readData('/api/v1/solar-battery').then(result => { if (active) setData(result) })
      .catch(() => undefined).finally(() => { if (active) setLoaded(true) })
    void load(); const timer = window.setInterval(load, 30000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])
  return { data, loaded }
}

/** The Home page's live card: GivEnergy while it is live, otherwise the Octopus Home Mini. */
export function EnergyNow({ historical }: { historical?: any }) {
  const { data, loaded } = useSolarBattery()
  if (!loaded) return <section className="card live-energy"><h3>Live energy</h3><p>Checking live readings…</p></section>
  if (data && isLive(data)) return <><SolarBatteryView data={data} /><DayEnergy /><HomeMini historical={historical} /></>
  return <>
    <LiveEnergy historical={historical} />
    {data && <SolarBatteryView data={data} />}
    {data?.connected && <DayEnergy />}
  </>
}
