import { useEffect, useState, type FormEvent } from 'react'
import { readData } from './routing'

// Parts of the Comfort page that show what the whole-house optimiser decided and why, how sure it is,
// whether the plan passed validation, how the heat pump has actually been running, and the advanced settings.

export type Finding = { severity: 'blocking' | 'warning' | 'info'; code: string; message: string; at: string | null }
export type Decision = { kind: string; code: string; text: string; at?: string }
export type BatteryWindow = { when: string; required_pct: number; target_pct: number; achievable_pct: number; feasible: boolean; reason: string }
export type V2Summary = {
  cost_gbp: number; baseline_gbp: number; saving_gbp: number; saving_before_adjustment_gbp?: number; stored_energy_adjustment_gbp?: number
  import_kwh: number; export_kwh: number; battery_losses_kwh?: number; heating_kwh?: number; hot_water_kwh?: number; solar_kwh?: number
  ending_soc_pct?: number | null; soc_at_end_of_cheap_pct?: number | null; cheap_ends_at?: string | null; battery_depleted_at?: string | null
  room_min_c?: number; room_max_c?: number; heating_hours?: number; target_changes?: number; penalty_points?: number; baseline: string
}
export type Cycling = { risk: 'low' | 'medium' | 'high' | 'unknown'; text: string; source?: string }
export type V2Plan = {
  engine?: 'v2' | 'legacy'; summary: V2Summary; confidence?: number
  validation?: { eligible: boolean; status: 'valid' | 'warnings' | 'blocked'; findings: Finding[] }
  decisions?: Decision[]; battery_windows?: BatteryWindow[]
  cycling?: { predicted: Cycling; observed: Cycling | null }
}

const money = (value: number) => new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(value)
const clock = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' })
const RISK: Record<string, string> = { low: 'Low', medium: 'Medium', high: 'High', unknown: 'Not known yet' }
const STATUS: Record<string, string> = { valid: 'Passed', warnings: 'Passed with notes', blocked: 'Blocked: would not be sent' }

function Tile({ label, value, note, tone }: { label: string; value: string; note?: string; tone?: string }) {
  return <div className={tone ? `plan-tile ${tone}` : 'plan-tile'}><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</div>
}

export function PlanSummary({ plan }: { plan: V2Plan }) {
  const s = plan.summary
  const cycling = plan.cycling?.observed && plan.cycling.observed.risk !== 'unknown' ? plan.cycling.observed : plan.cycling?.predicted
  const status = plan.validation?.status ?? 'valid'
  const adjustment = s.stored_energy_adjustment_gbp ?? 0
  return <div className="plan-summary" aria-label="Plan summary">
    <Tile label="Expected saving" value={money(s.saving_gbp)} tone={s.saving_gbp > 0 ? 'good' : undefined}
      note={Math.abs(adjustment) >= 0.01 ? `Includes ${money(adjustment)} for energy left in the battery and floors` : `${money(s.cost_gbp)} against ${money(s.baseline_gbp)}`} />
    {s.soc_at_end_of_cheap_pct != null && <Tile label="Battery when cheap power ends" value={`${s.soc_at_end_of_cheap_pct}%`}
      note={s.cheap_ends_at ? `Predicted at ${clock(s.cheap_ends_at)}` : undefined} />}
    {s.soc_at_end_of_cheap_pct != null && <Tile label="Battery runs down" value={s.battery_depleted_at ? clock(s.battery_depleted_at) : 'Not before cheap power'}
      note="To its reserve, as forecast" />}
    {s.room_min_c != null && <Tile label="Rooms" value={`${s.room_min_c.toFixed(1)}–${s.room_max_c?.toFixed(1)}°`} note="Predicted range" />}
    {s.heating_hours != null && <Tile label="Heating" value={`${s.heating_hours.toFixed(1)} h`}
      note={`${s.target_changes ?? 0} target change${s.target_changes === 1 ? '' : 's'}`} />}
    {cycling && <Tile label={cycling.source === 'measured' ? 'Cycling (observed)' : 'Cycling risk'} value={RISK[cycling.risk] ?? cycling.risk}
      tone={cycling.risk === 'high' ? 'warn' : undefined} note={cycling.text} />}
    {plan.confidence != null && <Tile label="Confidence" value={`${Math.round(plan.confidence * 100)}%`} note="Forecasts, house model and data freshness" />}
    <Tile label="Checks" value={STATUS[status] ?? status} tone={status === 'blocked' ? 'warn' : undefined}
      note={plan.validation ? `${plan.validation.findings.filter(f => f.severity !== 'info').length} notes` : undefined} />
  </div>
}

export function PlanDecisions({ plan }: { plan: V2Plan }) {
  const decisions = plan.decisions ?? []
  const findings = plan.validation?.findings ?? []
  const short = (plan.battery_windows ?? []).filter(w => w.target_pct && !w.feasible)
  if (!decisions.length && !findings.length) return null
  return <>
    {decisions.length > 0 && <><h4>Why</h4><ul className="plan-decisions">{decisions.map((d, i) => <li key={d.code + i} className={`decision-${d.kind}`}>{d.text}</li>)}</ul></>}
    {short.map(w => <p key={w.when} className="plan-hint">{w.when}: asking the battery for {w.target_pct}%, but about {Math.round(w.achievable_pct)}% is achievable. The plan uses the achievable figure.</p>)}
    {findings.length > 0 && <details className="plan-more"><summary>Plan checks ({findings.length})</summary>
      <ul className="plan-findings">{findings.map((f, i) => <li key={f.code + i} className={`finding-${f.severity}`}><b>{f.severity === 'blocking' ? 'Blocking' : f.severity === 'warning' ? 'Warning' : 'Note'}</b> {f.message}</li>)}</ul>
    </details>}
  </>
}

type Metrics = { available: boolean; hours_covered: number; starts_per_hour: number | null; starts_per_day: number | null; average_runtime_min: number | null; duty_cycle: number | null; resets: number; gaps: number }
type Performance = {
  last_24h: Metrics; last_7d: Metrics; trend: { day: string; starts_per_hour: number | null; average_runtime_min: number | null }[]
  assessment: Cycling; cop: { heating: number | null; hot_water: number | null }; unavailable: Record<string, string>; note: string
  thresholds: { investigate_starts_per_hour: number; preferred_runtime_min: number }
}

const value = (v: number | null | undefined, unit = '', digits = 1) => v == null ? 'Not available' : `${v.toFixed(digits)}${unit}`
const UNAVAILABLE_LABEL: Record<string, string> = {
  median_runtime_min: 'Median run time', short_cycles: 'Short cycles', mean_time_between_cycles_min: 'Time between cycles',
  average_modulation_pct: 'Modulation', flow_return_delta_c: 'Flow–return difference', defrost_cycles: 'Defrost cycles',
  auxiliary_heater_hours: 'Auxiliary heater', heating_cop: 'Heating COP', hot_water_cop: 'Hot water COP',
}

export function HeatPumpPerformance() {
  const [data, setData] = useState<Performance | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    readData('/api/v1/heat-pump/performance').then(v => { if (v && v.last_24h) setData(v); else setError('No heat pump performance data yet.') })
      .catch(() => setError('Could not load heat pump performance.'))
  }, [])
  if (!data) return <section className="card hp-performance"><h3>Heat pump performance</h3><p className="muted">{error || 'Loading…'}</p></section>
  const day = data.last_24h, week = data.last_7d
  const max = Math.max(1, ...data.trend.map(t => t.starts_per_hour ?? 0), data.thresholds.investigate_starts_per_hour)
  return <section className="card hp-performance" aria-labelledby="hp-performance-heading">
    <h3 id="hp-performance-heading">Heat pump performance</h3>
    <p className="muted">Measured from Vaillant's compressor counters and hourly energy. {data.assessment.text}</p>
    <div className="plan-summary">
      <Tile label="Starts an hour (24 h)" value={value(day.starts_per_hour)} tone={data.assessment.risk === 'high' ? 'warn' : undefined}
        note={`Investigate above ${data.thresholds.investigate_starts_per_hour}`} />
      <Tile label="Average run (24 h)" value={value(day.average_runtime_min, ' min', 0)} note={`Preferred ${data.thresholds.preferred_runtime_min} min or more`} />
      <Tile label="Running (24 h)" value={day.duty_cycle == null ? 'Not available' : `${Math.round(day.duty_cycle * 100)}%`} note="Share of time the compressor ran" />
      <Tile label="Starts a day (7 days)" value={value(week.starts_per_day, '', 0)} />
      <Tile label="Heating COP" value={value(data.cop.heating, '', 2)} />
      <Tile label="Hot water COP" value={value(data.cop.hot_water, '', 2)} />
    </div>
    {data.trend.length > 0 && <div className="hp-trend" role="img" aria-label="Starts an hour, day by day">
      {data.trend.map(t => <div key={t.day}><i style={{ height: `${((t.starts_per_hour ?? 0) / max) * 100}%` }} /><small>{new Date(t.day).toLocaleDateString('en-GB', { weekday: 'short' })}</small></div>)}
    </div>}
    <details className="plan-more"><summary>Not available from your equipment</summary>
      <ul className="plan-findings">{Object.entries(data.unavailable).map(([k, why]) => <li key={k}><b>{UNAVAILABLE_LABEL[k] ?? k}</b> {why}</li>)}</ul>
      <small>{data.note}</small>
    </details>
  </section>
}

type Advanced = Record<string, any> & { saved?: boolean }
const NUMBER_FIELDS: [string, string, string, number, number, number][] = [
  ['min_target_duration_min', 'Shortest heating target', 'min', 60, 480, 30],
  ['max_preheat_uplift_c', 'Most pre-heat above target', '°C', 0, 2, 0.5],
  ['min_saving_gbp', 'Smallest saving worth a change', '£', 0, 5, 0.05],
  ['solar_conservatism', 'Share of solar forecast relied on', '×', 0.2, 1, 0.05],
  ['min_forecast_confidence', 'Forecast confidence needed', '×', 0, 1, 0.05],
  ['heat_pump_min_output_kw', 'Heat pump minimum output', 'kW', 0.5, 20, 0.1],
  ['cylinder_litres', 'Hot water cylinder', 'litres', 50, 500, 10],
]

export function AdvancedSettings({ onSaved }: { onSaved?: () => void }) {
  const [s, setS] = useState<Advanced | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  useEffect(() => { readData('/api/v1/optimiser/settings').then(v => { if (v && 'engine' in v && 'thermal_mass' in v) setS(v) }).catch(() => undefined) }, [])
  if (!s) return null
  const edit = (k: string, v: any) => { setS({ ...s, [k]: v }); setStatus('') }
  const save = async (event: FormEvent) => {
    event.preventDefault(); setError('')
    const { saved: _saved, ...body } = s
    try {
      const response = await fetch('/api/v1/optimiser/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const result = await response.json()
      if (!response.ok) { setError(typeof result.detail === 'string' ? result.detail : 'Check the values and try again.'); return }
      setS(result); setStatus('Saved. The plan above now uses these settings.'); onSaved?.()
    } catch { setError('The server could not be reached. Try again.') }
  }
  const select = (k: string, label: string, options: [string, string][]) => <label>{label}
    <select value={s[k]} onChange={e => edit(k, e.target.value)}>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
  return <details className="card plan-more advanced-settings"><summary>Advanced optimisation settings</summary>
    <form onSubmit={save}>
      <p className="muted">Preferences for how the optimiser plans. They aren't safety limits: the heat pump's own protections always apply. Nothing here turns on live control.</p>
      <div className="plan-fields">
        {select('engine', 'Planner', [['v2', 'Whole-house optimiser'], ['legacy', 'Previous planner']])}
        {select('heating_system', 'Heating system', [['ufh', 'Underfloor (wet)'], ['radiators', 'Radiators'], ['mixed', 'Mixed']])}
        {select('thermal_mass', 'Thermal mass', [['high', 'High (screed floors, solid walls)'], ['medium', 'Medium'], ['low', 'Low (timber, light)']])}
        {select('cycling_sensitivity', 'Cycling sensitivity', [['low', 'Low'], ['normal', 'Normal'], ['high', 'High']])}
        {select('priority', 'Priority', [['cost', 'Lowest cost'], ['balanced', 'Balanced'], ['comfort', 'Comfort first']])}
        {select('room_influence', 'Room influence', [['auto', 'From the controller'], ['inactive', 'Off (weather compensation)'], ['active', 'On']])}
        {NUMBER_FIELDS.map(([k, label, unit, min, max, step]) =>
          <label key={k}>{label} ({unit})<input type="number" inputMode="decimal" min={min} max={max} step={step} value={s[k] ?? ''}
            placeholder={s[k] == null ? 'From equipment' : undefined} onChange={e => edit(k, e.target.value === '' ? null : Number(e.target.value))} /></label>)}
        <label className="check"><input type="checkbox" checked={!!s.battery_to_ev} onChange={e => edit('battery_to_ev', e.target.checked)} /> Let the home battery charge the EV</label>
        <label className="check"><input type="checkbox" checked={!!s.dhw_boost_heat_pump_only} onChange={e => edit('dhw_boost_heat_pump_only', e.target.checked)} /> Hot water boost uses the heat pump only (checked with your installer)</label>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      {status && <p className="connection-ok" role="status">{status}</p>}
      <button className="secondary-button">Save advanced settings</button>
    </form>
  </details>
}
