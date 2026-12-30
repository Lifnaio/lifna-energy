import { useEffect, useState } from 'react'
import { readData, RouteLink } from './routing'
import { Icon } from './ui'

type HeatDay = { date: string; mean_c: number; min_c: number; max_c: number; degree_days: number; kwh: number; range_kwh: [number, number]; cost_gbp: string | null }
type SolarDay = { date: string; rating: 'sunny' | 'mixed' | 'dull' | null; radiation_kwh_m2: number | null; sunshine_hours: number | null; kwh: number | null; value_gbp: string | null }
export type Forecast = {
  available: boolean; message?: string
  heating: null | { available: boolean; message: string; source?: 'heat_pump_meter' | 'whole_home'; basis?: string; days?: HeatDay[]; week_kwh?: number; week_cost_gbp?: string | null; rate_pence?: number | null; model?: { kwh_per_degree_day: number; base_kwh: number; r_squared: number; days_used: number }; days_used?: number }
  solar: null | { available: boolean; days: SolarDay[]; best_day: string | null; generation_basis: string | null; week_kwh: number | null; message: string }
}
const money = (value: string | number) => new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(Number(value))
const weekday = (date: string) => new Date(date + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric' })
const RATING = { sunny: 'Sunny', mixed: 'Some sun', dull: 'Dull' }
const ICON = { sunny: 'solar', mixed: 'weather', dull: 'cloud' } as const

export function HeatPumpForecast({ heating }: { heating: Forecast['heating'] }) {
  if (!heating) return null
  if (!heating.available || !heating.days) return <section className="card forecast-card"><h3>Heat pump cost forecast</h3><p>{heating.message}</p><small>The forecast learns from at least two weeks of complete daily readings with varied temperatures.</small></section>
  const max = Math.max(...heating.days.map(d => d.range_kwh[1]), 1)
  return <section className="card forecast-card">
    <h3>Heat pump cost forecast · next 7 days</h3>
    <dl className="usage-summary"><div><dt>{heating.source === 'heat_pump_meter' ? 'Heat pump electricity' : 'Heating electricity'}</dt><dd className="hero">{heating.week_kwh?.toFixed(0)} kWh</dd></div><div><dt>Estimated cost</dt><dd className="hero">{heating.week_cost_gbp ? money(heating.week_cost_gbp) : 'Not available'}</dd></div></dl>
    <ol className="forecast-days">{heating.days.map(day => <li key={day.date} aria-label={`${weekday(day.date)}: ${day.mean_c.toFixed(0)} degrees average, about ${day.kwh} kWh${day.cost_gbp ? `, ${money(day.cost_gbp)}` : ''}`}>
      <b>{weekday(day.date)}</b><span className="temp">{day.min_c.toFixed(0)}° / {day.max_c.toFixed(0)}°</span>
      <span className="meter" aria-hidden="true"><i style={{ width: `${(day.kwh / max) * 100}%` }} /></span>
      <span>{day.kwh.toFixed(1)} kWh</span><span>{day.cost_gbp ? money(day.cost_gbp) : '—'}</span>
    </li>)}</ol>
    <p className="usage-basis">{heating.basis} {heating.model && `About ${heating.model.kwh_per_degree_day.toFixed(1)} kWh more per degree colder (learned from ${heating.model.days_used} days).`} {heating.rate_pence != null && `Priced at ${heating.rate_pence.toFixed(1)}p/kWh, your recent average.`} {heating.message}</p>
  </section>
}

export function SolarForecast({ solar }: { solar: Forecast['solar'] }) {
  if (!solar?.available) return null
  return <section className="card forecast-card">
    <h3>Sunny days for solar · next 7 days</h3>
    {solar.best_day && <p>Best day: <b>{weekday(solar.best_day)}</b>{solar.week_kwh != null && ` · about ${solar.week_kwh.toFixed(0)} kWh expected this week`}</p>}
    <ol className="solar-days">{solar.days.map(day => <li key={day.date} className={day.rating ? `rating-${day.rating}` : ''}>
      <b>{weekday(day.date)}</b><span className="sun-icon" aria-hidden="true">{day.rating ? <Icon name={ICON[day.rating]} /> : '·'}</span>
      <span>{day.rating ? RATING[day.rating] : 'No data'}</span>
      <small>{day.sunshine_hours != null ? `${day.sunshine_hours.toFixed(1)} h sun` : ''}</small>
      {day.kwh != null && <small>~{day.kwh.toFixed(1)} kWh{day.value_gbp ? ` · ${money(day.value_gbp)}` : ''}</small>}
    </li>)}</ol>
    <p className="usage-basis">{solar.message} {solar.generation_basis}{!solar.generation_basis && <> <RouteLink href="/settings/integrations/octopus">Add array size →</RouteLink></>}</p>
  </section>
}

export function EnergyForecast({ only }: { only?: 'heating' | 'solar' }) {
  const [data, setData] = useState<Forecast | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { let active = true; readData('/api/v1/energy/forecast').then(r => { if (active) setData(r) }).catch(() => { if (active) setError('Could not load the forecast.') }); return () => { active = false } }, [])
  if (error) return <section className="card forecast-card"><p role="alert">{error}</p></section>
  if (!data) return <section className="card forecast-card" role="status">Loading the week-ahead forecast…</section>
  if (!data.available) return <section className="card forecast-card"><h3>Week-ahead forecast</h3><p>{data.message}</p></section>
  return <>{only !== 'solar' && <HeatPumpForecast heating={data.heating} />}{only !== 'heating' && <SolarForecast solar={data.solar} />}</>
}
