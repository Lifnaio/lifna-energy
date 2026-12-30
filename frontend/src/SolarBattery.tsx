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

type NodeKey = 'solar' | 'battery' | 'grid' | 'home'
type Node = { x: number; y: number; label: string; colour: string }
const NODES: Record<NodeKey, Node> = {
  solar: { x: 200, y: 38, label: 'Solar', colour: '#f59e0b' },
  grid: { x: 58, y: 140, label: 'Grid', colour: 'var(--muted)' },
  battery: { x: 342, y: 140, label: 'Battery', colour: '#6366f1' },
  home: { x: 200, y: 140, label: 'Home', colour: 'var(--chart-accent)' },
}
const NODE_R = 30

export function batteryColour(soc?: number) {
  if (soc === undefined) return '#94a3b8'
  return soc < 20 ? '#ef4444' : soc < 50 ? '#f59e0b' : '#10b981'
}

/** A line between a source and the home; moving dots show which way power goes and how much. */
function Flow({ from, watts, towardHome }: { from: Exclude<NodeKey, 'home'>; watts?: number; towardHome: boolean }) {
  const a = NODES[from], b = NODES.home
  const active = watts !== undefined && Math.abs(watts) >= QUIET_W
  const dx = b.x - a.x, dy = b.y - a.y, length = Math.hypot(dx, dy)
  const ax = a.x + dx / length * (NODE_R + 4), ay = a.y + dy / length * (NODE_R + 4)
  const bx = b.x - dx / length * (NODE_R + 4), by = b.y - dy / length * (NODE_R + 4)
  const d = towardHome ? `M${ax},${ay} L${bx},${by}` : `M${bx},${by} L${ax},${ay}`
  // Faster dots for more power: 0.6 s at 5 kW and above, 2.4 s near zero.
  const speed = active ? Math.max(.6, 2.4 - Math.abs(watts!) / 5000 * 1.8) : 0
  return <g className={active ? 'energy-flow-line active' : 'energy-flow-line'}>
    <path d={d} stroke={active ? a.colour : 'var(--line)'} strokeOpacity={active ? .25 : 1} strokeWidth="4" strokeLinecap="round" fill="none" />
    {active && <path d={d} className="flow-dots" stroke={a.colour} strokeWidth="5" strokeLinecap="round" fill="none"
      strokeDasharray="0.1 18" style={{ animationDuration: `${speed}s` }} />}
  </g>
}

const ICONS: Record<NodeKey, string> = {
  solar: 'M12 3v2M12 19v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M3 12h2M19 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8z',
  grid: 'M8 21l4-18l4 18M6 8h12M5 13h14M9.5 13l5 8M14.5 13l-5 8',
  home: 'M3 11l9-7l9 7M5 10v10h14V10M10 20v-6h4v6',
  battery: '',
}

export function EnergyFlow({ values }: { values: Record<string, number> }) {
  const v = values
  const soc = v.battery_soc_pct
  const node = (key: NodeKey, value: string, status?: string) => {
    const n = NODES[key]
    return <g key={key} className={`flow-node node-${key}`}>
      <circle cx={n.x} cy={n.y} r={NODE_R} fill="var(--surface)" stroke={key === 'home' ? n.colour : 'var(--line)'} strokeWidth={key === 'home' ? 2.5 : 1.5} />
      {key === 'battery' ? <g transform={`translate(${n.x - 9},${n.y - 15})`}>
        <rect x="5" y="0" width="8" height="3" rx="1" fill="#94a3b8" />
        <rect x="0" y="3" width="18" height="27" rx="4" fill="none" stroke="#94a3b8" strokeWidth="2" />
        <rect className="battery-fill" x="3" y={6 + 21 * (1 - (soc ?? 0) / 100)} width="12" height={21 * (soc ?? 0) / 100} rx="2" fill={batteryColour(soc)} />
      </g> : <g transform={`translate(${n.x - 12},${n.y - 12})`}><path d={ICONS[key]} fill="none" stroke={n.colour} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></g>}
      {key === 'solar' ? <>
        {/* Beside the sun, so the line down to the home stays clear. */}
        <text x={n.x + NODE_R + 12} y={n.y + 2} textAnchor="start" className="energy-flow-value">{value}</text>
        <text x={n.x + NODE_R + 12} y={n.y + 17} textAnchor="start" className="energy-flow-label">{status ?? n.label}</text>
      </> : <>
        <text x={n.x} y={n.y + NODE_R + 18} textAnchor="middle" className="energy-flow-value">{value}</text>
        <text x={n.x} y={n.y + NODE_R + 33} textAnchor="middle" className="energy-flow-label">{status ?? n.label}</text>
      </>}
    </g>
  }
  const grid = v.grid_power_w
  const gridStatus = grid === undefined ? 'Grid' : Math.abs(grid) < QUIET_W ? 'Grid · idle' : grid > 0 ? 'Grid · importing' : 'Grid · exporting'
  const battery = v.battery_power_w
  const batteryStatus = battery === undefined || Math.abs(battery) < QUIET_W ? 'Battery · idle' : battery > 0 ? `Battery · ${power(battery)} out` : `Battery · ${power(battery)} in`
  return <svg className="energy-flow" viewBox="0 0 400 210" role="img"
    aria-label={`Solar ${power(v.solar_power_w)}, battery ${batteryText(v.battery_power_w).toLowerCase()}, grid ${gridText(v.grid_power_w).toLowerCase()}, home using ${power(v.home_power_w)}`}>
    <Flow from="solar" watts={v.solar_power_w} towardHome />
    <Flow from="grid" watts={grid} towardHome={(grid ?? 0) > 0} />
    <Flow from="battery" watts={battery} towardHome={(battery ?? 0) > 0} />
    {node('solar', power(v.solar_power_w), 'Solar')}
    {node('grid', power(grid), gridStatus)}
    {node('battery', soc === undefined ? power(battery) : `${Math.round(soc)}%`, batteryStatus)}
    {node('home', power(v.home_power_w), 'Home use')}
  </svg>
}

/** Where the home's power is coming from right now, as shares of one bar. */
export function sourceShares(v: Record<string, number>) {
  const solar = Math.max(0, v.solar_power_w ?? 0)
  const battery = Math.max(0, v.battery_power_w ?? 0)
  const grid = Math.max(0, v.grid_power_w ?? 0)
  const home = v.home_power_w ?? solar + battery + grid
  if (home < QUIET_W) return []
  // Solar first, then battery, then grid; solar beyond the home's needs is charging or exporting.
  const fromSolar = Math.min(solar, home), fromBattery = Math.min(battery, home - fromSolar), fromGrid = Math.max(0, home - fromSolar - fromBattery)
  return ([['solar', 'Solar', fromSolar], ['battery', 'Battery', fromBattery], ['grid', 'Grid', fromGrid]] as const)
    .filter(([, , w]) => w >= QUIET_W).map(([key, label, w]) => ({ key, label, pct: Math.round(w / home * 100) }))
}

export function SolarBatteryView({ data, now = Date.now() }: { data: SolarBatteryData; now?: number }) {
  if (!data.connected) return <section className="card"><h3>Solar and battery</h3><p>Connect GivEnergy to see solar, battery and grid here. On a cloud install, pair lifnaEnergy in Home Assistant under <RouteLink href="/settings">Settings</RouteLink>.</p></section>
  const v = data.values
  const live = isLive(data, now)
  const at = new Date(data.observed_at).toLocaleTimeString('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit' })
  const shares = sourceShares(v)
  const chips: [string, string, string | undefined][] = [
    ['solar', 'Solar', v.solar_today_kwh === undefined ? undefined : energy(v.solar_today_kwh)],
    ['grid-import', 'Imported', v.import_today_kwh === undefined ? undefined : energy(v.import_today_kwh)],
    ['grid-export', 'Exported', v.export_today_kwh === undefined ? undefined : energy(v.export_today_kwh)],
    ['home', 'Home used', v.home_today_kwh === undefined ? undefined : energy(v.home_today_kwh)],
    ['battery', 'Battery in / out', v.battery_charge_today_kwh === undefined ? undefined : `${v.battery_charge_today_kwh.toFixed(1)} / ${energy(v.battery_discharge_today_kwh)}`],
  ]
  return <section className="card live-energy solar-battery" aria-label="Live energy from GivEnergy">
    <div className="live-energy-head"><h3>Live energy</h3><span className={'live-dot ' + (live ? 'on' : 'off')}>{live ? `Live · ${at}` : `Last reading ${at}`}</span></div>
    <EnergyFlow values={v} />
    {shares.length > 0 && <div className="source-split" aria-label="Where your home's power is coming from">
      <div className="source-bar">{shares.map(s => <i key={s.key} className={`src-${s.key}`} style={{ width: `${s.pct}%` }} />)}</div>
      <p>Powering your home: {shares.map(s => <span key={s.key} className={`src-${s.key}`}>{s.label} {s.pct}%</span>)}</p>
    </div>}
    {chips.some(c => c[2] !== undefined) && <div className="today-chips" aria-label="Today so far">
      <span className="today-label">Today</span>
      {chips.filter(c => c[2] !== undefined).map(([key, label, value]) => <span key={key} className={`today-chip chip-${key}`}><small>{label}</small><b>{value}</b></span>)}
    </div>}
    <p className="chart-note">{live ? 'From your GivEnergy inverter.' : `No new GivEnergy readings since ${at}.`} Monitoring only: lifnaEnergy doesn’t change your battery.</p>
  </section>
}

type DayPoint = { at: string; solar_power_w?: number; home_power_w?: number; grid_power_w?: number; battery_power_w?: number; battery_soc_pct?: number }
export type DayData = { date: string; from: string; to: string; available: boolean; points: DayPoint[]; totals: Record<string, number>; first_date: string | null }

const SERIES = [
  { key: 'solar_power_w', label: 'Solar', colour: '#d97706' },
  { key: 'home_power_w', label: 'Home use', colour: 'var(--chart-home)' },
  { key: 'grid_power_w', label: 'Grid (+ import, − export)', colour: '#dc2626' },
  { key: 'battery_power_w', label: 'Battery (+ discharge, − charge)', colour: 'var(--chart-battery)' },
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
      <div className="chart-scroll"><svg className="day-energy-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Solar, home use, grid and battery power through the day. Day totals are listed below the chart."
        onMouseMove={e => pick(e.clientX, e.currentTarget.getBoundingClientRect())} onMouseLeave={() => setActive(null)}>
        {ticks.map(v => <g key={v}><line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="var(--line)" /><text x={left - 6} y={y(v) + 4} textAnchor="end">{(v / 1000).toFixed(1)} kW</text></g>)}
        {!hidden.battery_soc_pct && [0, 50, 100].map(pct => <text key={pct} x={right + 6} y={ySoc(pct) + 4} className="soc-axis">{pct}%</text>)}
        <line x1={left} x2={right} y1={y(0)} y2={y(0)} stroke="#94a3b8" />
        {[0, 3, 6, 9, 12, 15, 18, 21, 24].map(h => { const at = new Date(start + h * 3600000).toISOString(); return <text key={h} x={x(at)} y={H - 18} textAnchor="middle">{String(h % 24).padStart(2, '0')}:00</text> })}
        {SERIES.filter(s => !hidden[s.key]).map(s => <path key={s.key} d={path(s.key)} fill="none" stroke={s.colour} strokeWidth={s.key === 'battery_soc_pct' ? 1.5 : 2} strokeDasharray={s.key === 'battery_soc_pct' ? '4 3' : undefined} />)}
        {point && <line x1={x(point.at)} x2={x(point.at)} y1={top} y2={bottom} stroke="var(--muted)" strokeDasharray="2 2" />}
      </svg></div>}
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
