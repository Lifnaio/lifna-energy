import { useEffect, useState } from 'react'
import { readData, RouteLink } from './routing'

// Live solar, battery and grid from GivEnergy (read locally, or copied from Home Assistant).

type SolarBatteryData = { connected: false } | { connected: true; observed_at: string; stale: boolean; values: Record<string, number> }

const power = (watts?: number) => watts === undefined ? '—' : Math.abs(watts) >= 1000 ? `${(Math.abs(watts) / 1000).toFixed(2)} kW` : `${Math.round(Math.abs(watts))} W`
const energy = (kwh?: number) => kwh === undefined ? '—' : `${kwh.toFixed(1)} kWh`

export function batteryText(watts?: number) {
  if (watts === undefined) return 'Unavailable'
  if (Math.abs(watts) < 20) return 'Idle'
  return watts > 0 ? `Discharging ${power(watts)}` : `Charging ${power(watts)}`
}

export function gridText(watts?: number) {
  if (watts === undefined) return 'Unavailable'
  if (Math.abs(watts) < 20) return 'No grid flow'
  return watts > 0 ? `Importing ${power(watts)}` : `Exporting ${power(watts)}`
}

export function SolarBatteryView({ data }: { data: SolarBatteryData }) {
  if (!data.connected) return <section className="card"><h3>Solar and battery</h3><p>Connect GivEnergy to see solar, battery and grid here. On a cloud install, pair lifnaEnergy in Home Assistant under <RouteLink href="/settings">Settings</RouteLink>.</p></section>
  const v = data.values
  const at = new Date(data.observed_at).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return <section className="card solar-battery" aria-label="Solar and battery">
    <h3>Solar and battery</h3>
    <div className="hp-tiles">
      <div className="hp-tile"><span>Solar</span><strong>{power(v.solar_power_w)}</strong></div>
      <div className="hp-tile"><span>Battery</span><strong>{v.battery_soc_pct === undefined ? '—' : `${Math.round(v.battery_soc_pct)}%`}</strong><small>{batteryText(v.battery_power_w)}</small></div>
      <div className="hp-tile"><span>Grid</span><strong>{gridText(v.grid_power_w)}</strong></div>
      <div className="hp-tile"><span>Home use</span><strong>{power(v.home_power_w)}</strong></div>
    </div>
    {(v.solar_today_kwh !== undefined || v.import_today_kwh !== undefined) && <p>Today: solar {energy(v.solar_today_kwh)} · imported {energy(v.import_today_kwh)} · exported {energy(v.export_today_kwh)} · home used {energy(v.home_today_kwh)}</p>}
    <small>{data.stale ? `No new readings since ${at}. ` : `From GivEnergy, last reading ${at}. `}Monitoring only: lifnaEnergy does not change your battery.</small>
  </section>
}

export function SolarBattery() {
  const [data, setData] = useState<SolarBatteryData | null>(null)
  useEffect(() => {
    let active = true
    const load = () => readData('/api/v1/solar-battery').then(result => { if (active) setData(result) }).catch(() => undefined)
    void load(); const timer = window.setInterval(load, 60000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])
  return data ? <SolarBatteryView data={data} /> : null
}
