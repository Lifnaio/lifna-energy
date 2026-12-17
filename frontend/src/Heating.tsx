import { useEffect, useState, type ReactNode } from 'react'
import { RouteLink } from './routing'

// Heat pump data from connected plugins (Vaillant today), via /api/v1/heating.

type Pricing = { reason: string; message: string; rates_through?: string | null }
type Value = { value: number; observed_at: string; stale: boolean } | null
type Seasonal = { scop: number | null; electric_kwh: number; heat_kwh: number; since: string; days: number; complete: boolean; modes: { mode: string; scop: number | null; electric_kwh: number; heat_kwh: number }[] }
type Day = { date: string; electric_kwh: number | null; heat_kwh: number | null; cop: number | null; cost_gbp: number | null; unpriced_kwh: number; modes: { mode: string; electric_kwh: number; heat_kwh: number }[] }
export type HeatingSummary = { connected: false } | {
  connected: true; zones: { name: string; temperature_c?: number; target_c?: number; observed_at: string; stale: boolean }[]
  outdoor: Value; flow: Value; hot_water: { temperature: Value; target: Value }; power_w: number | null; days: Day[]; energy_through: string | null; pricing?: Pricing | null; seasonal?: Seasonal | null
}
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

export function HeatPumpPanel({ fallback }: { fallback: ReactNode }) {
  const { data, error } = useJson<HeatingSummary>('/api/v1/heating')
  if (error) return <section className="card"><p role="alert">{error}</p></section>
  if (!data) return <section className="card"><p role="status">Loading heat pump data…</p></section>
  if (!data.connected) return fallback
  const today = data.days[0]
  const stale = [data.outdoor, data.flow, data.hot_water.temperature, ...data.zones].some(item => item?.stale)
  return <>
    <section className="card hp-live" aria-label="Heat pump now">
      <h3>Now</h3>
      <div className="hp-tiles">
        {data.zones.map(zone => <Tile key={zone.name} label={zone.name} value={temp(zone.temperature_c)} detail={zone.target_c !== undefined ? `Target ${temp(zone.target_c)}` : undefined} />)}
        <Tile label="Outdoor" value={temp(data.outdoor?.value)} />
        <Tile label="Hot water" value={temp(data.hot_water.temperature?.value)} detail={data.hot_water.target ? `Target ${temp(data.hot_water.target.value)}` : undefined} />
        <Tile label="Flow temperature" value={temp(data.flow?.value)} />
        <Tile label="Heat pump power" value={data.power_w === null ? '—' : `${data.power_w} W`} />
      </div>
      <small>{stale ? 'Some values are more than an hour old; Vaillant may be unreachable.' : `From Vaillant, updated every 15 minutes${data.outdoor ? `, last at ${clock(data.outdoor.observed_at)}` : ''}.`} Monitoring only: lifnaEnergy does not change your heating.</small>
    </section>
    <section className="card hp-today" aria-label="Heat pump today">
      <h3>Today</h3>
      <div className="hp-tiles">
        <Tile label="Electricity used" value={kwh(today.electric_kwh)} />
        <Tile label="Heat delivered" value={kwh(today.heat_kwh)} />
        <Tile label="Efficiency (COP)" value={today.cop === null ? '—' : today.cop.toFixed(1)} detail={today.cop === null ? undefined : `${today.cop.toFixed(1)} kWh of heat per kWh of electricity`} />
        <Tile label="Cost" value={costText(today.cost_gbp, today.unpriced_kwh)} detail={today.unpriced_kwh > 0 && data.pricing ? data.pricing.message : 'At your Octopus import rates'} />
      </div>
      {today.modes.length > 0 && <p>{today.modes.map(mode => `${mode.mode}: ${mode.electric_kwh.toFixed(1)} kWh used, ${mode.heat_kwh.toFixed(1)} kWh heat`).join(' · ')}</p>}
      <small>Vaillant reports energy hourly and a few hours behind{data.energy_through ? `; figures run to ${clock(data.energy_through)}` : ''}. Efficiency and heat are Vaillant's own estimates.</small>
    </section>
    {data.seasonal && <SeasonalCop seasonal={data.seasonal} />}
    <section className="card" aria-label="Heat pump last 7 days">
      <h3>Last 7 days</h3>
      <table className="plugin-readings hp-days"><thead><tr><th scope="col">Day</th><th scope="col">Electricity</th><th scope="col">Heat</th><th scope="col">COP</th><th scope="col">Cost</th></tr></thead>
        <tbody>{data.days.map(day => <tr key={day.date}><th scope="row">{weekday(day.date)}</th><td>{kwh(day.electric_kwh)}</td><td>{kwh(day.heat_kwh)}</td><td>{day.cop === null ? '—' : day.cop.toFixed(1)}</td><td>{day.electric_kwh === null ? '—' : costText(day.cost_gbp, day.unpriced_kwh)}</td></tr>)}</tbody>
      </table>
      <small>Days before the heat pump was connected show —. <RouteLink href="/costs">See heat pump cost by period on Costs →</RouteLink></small>
    </section>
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
