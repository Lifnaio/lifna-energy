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
  if (data && isLive(data)) return <><SolarBatteryView data={data} /><HomeMini historical={historical} /></>
  return <>
    <LiveEnergy historical={historical} />
    {data && <SolarBatteryView data={data} />}
  </>
}
