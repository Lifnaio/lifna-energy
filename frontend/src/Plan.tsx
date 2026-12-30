import { useEffect, useState, type CSSProperties, type FormEvent } from 'react'
import { PlanSuggestions } from './PlanSuggestions'
import { readData } from './routing'
import { AdvancedSettings, HeatPumpPerformance, PlanDecisions, PlanSummary, type V2Plan } from './OptimiserPanels'
import './plan.css'

// Comfort target and the practice-mode plan, on the Comfort page.
// The plan shows what lifnaEnergy would do over the next 24 hours and why. Nothing is sent to equipment.

export type OctopusEvent = { kind: 'saving_session' | 'happy_hour'; start: string; end: string }
export type OctopusEvents = { state: 'not_connected' | 'waiting' | 'available' | 'unavailable'; checked_at: string | null; joined_campaign: boolean; events: OctopusEvent[] }
export type ComfortSettings = {
  target_c: number; band_c: number; season: 'auto' | 'heating' | 'cooling' | 'off'
  cooling_enabled: boolean; cooling_target_c: number
  setback_enabled: boolean; setback_start: string; setback_end: string; setback_c: number
  battery_capacity_kwh: number; battery_max_kw: number; battery_reserve_pct: number; hot_water_kwh: number
  events: OctopusEvent[]; saved?: boolean
}
type Action = { kind: 'battery' | 'heating' | 'cooling' | 'hot_water'; mode: string; start: string; end: string; when: string; title: string; reason: string }
type Slot = {
  start: string; end: string; level: 'cheap' | 'standard' | 'peak' | 'unknown'; event: string | null
  import_pence: number | null; outdoor_c: number | null; solar_kwh: number; load_kwh: number
  battery: { mode: string; target_pct: number | null; soc_pct: number | null }
  heating: { action: string; setpoint_c: number | null }; hot_water: boolean; cost_gbp: number; reasons: string[]
  reliable?: boolean; price_source?: string; ev_kwh?: number; room_c?: number
}
export type Plan = { available: false; message: string } | {
  available: true; mode: 'practice'; generated_at: string; season: 'heating' | 'cooling' | 'off'; season_reason: string
  comfort: { room_c: number; target_c: number; band_c: number; state: 'comfortable' | 'cool' | 'warm' } | null
  summary: { cost_gbp: number; baseline_gbp: number; saving_gbp: number; import_kwh: number; export_kwh: number; baseline: string }
  highlights: Action[]; actions: Action[]; slots: Slot[]
  would_send: { summary: string; state: string }[]
  house_model: { kwh_per_degree_day: number; source: string; days_used: number }
  notes: string[]; message: string; settings_saved?: boolean
  control?: { battery: 'live' | 'practice'; reason: string | null }
} & Partial<Omit<V2Plan, 'summary'>>
type Command = { id: string; action: string; params: any; state: string; reason: string; created_at: string; finished_at: string | null; detail: string | null }
export type Control = {
  live_commands_allowed: boolean; battery_enabled: boolean; paused: boolean; pause_reason: string | null; snapshot_taken_at: string | null
  gate: { open: boolean; reason: string | null; local?: boolean; checks: Record<string, boolean>; agent_last_seen: string | null; battery_last_seen: string | null }
  commands: Command[]
}

const money = (value: number) => new Intl.NumberFormat('en-GB', { style: 'currency', currency: 'GBP' }).format(value)
const clock = (iso: string) => new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/London' })
const day = (iso: string) => new Date(iso).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'Europe/London' })
const when = (event: OctopusEvent) => `${day(event.start)} ${clock(event.start)}–${clock(event.end)}`
const ICON: Record<string, string> = { battery: '🔋', heating: '♨', cooling: '❄', hot_water: '🚿' }
const EVENT_LABEL = { saving_session: 'Saving Session or Power Down', happy_hour: 'Happy Hour (free electricity)' } as const

function localInput(iso: string) {
  const d = new Date(iso), pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function Segmented<T extends string | number>({ label, value, options, onChange }: { label: string; value: T; options: [T, string][]; onChange: (value: T) => void }) {
  return <div className="segmented setting-segmented" role="radiogroup" aria-labelledby={label}>
    {options.map(([option, text]) => <button key={String(option)} type="button" role="radio" aria-checked={option === value} aria-selected={option === value} onClick={() => onChange(option)}>{text}</button>)}
  </div>
}

function Switch({ checked, onChange, label, hint }: { checked: boolean; onChange: (checked: boolean) => void; label: string; hint?: string }) {
  return <label className="switch-row">
    <span className="setting-text"><span>{label}</span>{hint && <small>{hint}</small>}</span>
    <input type="checkbox" role="switch" checked={checked} onChange={e => onChange(e.target.checked)} />
    <i className="switch" aria-hidden="true" />
  </label>
}

function MiniStepper({ label, value, min, max, onChange }: { label: string; value: number; min: number; max: number; onChange: (value: number) => void }) {
  const set = (next: number) => onChange(Math.max(min, Math.min(max, +next.toFixed(1))))
  return <div className="mini-stepper" role="group" aria-label={label}>
    <button type="button" onClick={() => set(value - 0.5)} disabled={value <= min} aria-label={`Lower ${label.toLowerCase()}`}>−</button>
    <output aria-live="polite">{value.toFixed(1)}<small>°C</small></output>
    <button type="button" onClick={() => set(value + 0.5)} disabled={value >= max} aria-label={`Raise ${label.toLowerCase()}`}>+</button>
  </div>
}

function UnitField({ label, unit, value, onChange, ...limits }: { label: string; unit: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void }) {
  return <label className="unit-field"><span>{label}</span>
    <span className="unit-input"><input type="number" inputMode="decimal" {...limits} value={value} onChange={e => onChange(Number(e.target.value))} /><em>{unit}</em></span>
  </label>
}

export function ComfortTargets({ onSaved }: { onSaved?: () => void }) {
  const [settings, setSettings] = useState<ComfortSettings | null>(null)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [eventKind, setEventKind] = useState<OctopusEvent['kind']>('happy_hour')
  const [eventStart, setEventStart] = useState('')
  const [eventHours, setEventHours] = useState(1)
  const [octopus, setOctopus] = useState<OctopusEvents | null>(null)
  useEffect(() => { readData('/api/v1/integrations/octopus/events').then(setOctopus).catch(() => setOctopus(null)) }, [])
  useEffect(() => { readData('/api/v1/comfort/settings').then(setSettings).catch(() => setError('Could not load your comfort settings. Try again shortly.')) }, [])
  if (!settings) return <section className="card comfort-targets">{error ? <p role="alert">{error}</p> : <p role="status">Loading comfort settings…</p>}</section>
  const edit = (changes: Partial<ComfortSettings>) => { setSettings({ ...settings, ...changes }); setStatus('') }
  const step = (amount: number) => edit({ target_c: Math.max(15, Math.min(25, +(settings.target_c + amount).toFixed(1))) })
  const save = async (event?: FormEvent, next: ComfortSettings = settings) => {
    event?.preventDefault(); if (saving) return
    setSaving(true); setError('')
    try {
      const { saved: _saved, ...body } = next
      const response = await fetch('/api/v1/comfort/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const result = await response.json()
      if (!response.ok) { setError(typeof result.detail === 'string' ? result.detail : 'Check the values and try again.'); return }
      setSettings(result); setStatus('Saved. The practice plan below now uses these settings.'); onSaved?.(); window.dispatchEvent(new CustomEvent('lifna:comfort-saved', { detail: result }))
    } catch { setError('The server could not be reached. Your changes are kept here; try again.') } finally { setSaving(false) }
  }
  const addEvent = () => {
    if (!eventStart) return
    const start = new Date(eventStart), end = new Date(start.getTime() + eventHours * 3600_000)
    const next = { ...settings, events: [...settings.events, { kind: eventKind, start: start.toISOString(), end: end.toISOString() }] }
    setSettings(next); setEventStart(''); save(undefined, next)
  }
  const removeEvent = (index: number) => { const next = { ...settings, events: settings.events.filter((_, i) => i !== index) }; setSettings(next); save(undefined, next) }
  return <section className="card comfort-targets" aria-labelledby="comfort-targets-heading">
    <h3 id="comfort-targets-heading">Comfort target</h3>
    <p className="muted">The temperature lifnaEnergy keeps the house at, for the lowest cost. Rooms may drift by the comfort band either side when that saves money.</p>
    <form onSubmit={save}>
      <div className="target-stepper">
        <button type="button" onClick={() => step(-0.5)} aria-label="Lower the target by half a degree">−</button>
        <strong aria-live="polite">{settings.target_c.toFixed(1)}°</strong>
        <button type="button" onClick={() => step(0.5)} aria-label="Raise the target by half a degree">+</button>
      </div>
      <div className="setting-rows">
        <div className="setting-row">
          <div className="setting-text"><span id="band-label">Comfort band</span><small>How far rooms may drift to save money</small></div>
          <Segmented label="band-label" value={settings.band_c} onChange={band_c => edit({ band_c })}
            options={[0.3, 0.5, 0.75, 1].map(v => [v, `±${v}°`])} />
        </div>
        <div className="setting-row">
          <div className="setting-text"><span id="season-label">Season</span><small>{settings.season === 'auto' ? 'Picked from the weather forecast' : 'Fixed until you change it'}</small></div>
          <Segmented label="season-label" value={settings.season} onChange={season => edit({ season })}
            options={[['auto', 'Auto'], ['heating', 'Heat'], ['cooling', 'Cool'], ['off', 'Off']]} />
        </div>
        <div className="setting-row">
          <Switch checked={settings.cooling_enabled} onChange={cooling_enabled => edit({ cooling_enabled })} label="Cool the house in summer" hint="Uses the heat pump to cool when it is hot" />
        </div>
        {settings.cooling_enabled && <div className="setting-row sub">
          <div className="setting-text"><span>Cooling target</span></div>
          <MiniStepper label="Cooling target" value={settings.cooling_target_c} min={20} max={28} onChange={cooling_target_c => edit({ cooling_target_c })} />
        </div>}
        <div className="setting-row">
          <Switch checked={settings.setback_enabled} onChange={setback_enabled => edit({ setback_enabled })} label="Cooler at night" hint="A lower target while you sleep" />
        </div>
        {settings.setback_enabled && <>
          <div className="setting-row sub">
            <div className="setting-text"><span>Night temperature</span></div>
            <MiniStepper label="Night temperature" value={settings.setback_c} min={12} max={22} onChange={setback_c => edit({ setback_c })} />
          </div>
          <div className="setting-row sub">
            <div className="setting-text"><span>Night hours</span></div>
            <div className="time-range">
              <input type="time" step={1800} aria-label="Night starts" value={settings.setback_start} onChange={e => edit({ setback_start: e.target.value })} />
              <span aria-hidden="true">to</span>
              <input type="time" step={1800} aria-label="Night ends" value={settings.setback_end} onChange={e => edit({ setback_end: e.target.value })} />
            </div>
          </div>
        </>}
      </div>
      <details className="plan-more"><summary>Battery and hot water</summary>
        <div className="unit-fields">
          <UnitField label="Battery size" unit="kWh" min={1} max={60} step={0.1} value={settings.battery_capacity_kwh} onChange={battery_capacity_kwh => edit({ battery_capacity_kwh })} />
          <UnitField label="Charge rate" unit="kW" min={0.5} max={12} step={0.1} value={settings.battery_max_kw} onChange={battery_max_kw => edit({ battery_max_kw })} />
          <UnitField label="Always keep" unit="%" min={4} max={100} step={1} value={settings.battery_reserve_pct} onChange={battery_reserve_pct => edit({ battery_reserve_pct })} />
          <UnitField label="Hot water per day" unit="kWh" min={0} max={10} step={0.5} value={settings.hot_water_kwh} onChange={hot_water_kwh => edit({ hot_water_kwh })} />
        </div>
        <small>Used to plan battery charging. A GivEnergy 9.5 kWh battery typically charges at about 3 kW.</small>
      </details>
      {error && <p className="form-error" role="alert">{error}</p>}
      {status && <p className="connection-ok" role="status">{status}</p>}
      <button className="primary-button" disabled={saving}>{saving ? 'Saving…' : settings.saved ? 'Save changes' : 'Save comfort target'}</button>
    </form>
    <div className="plan-events">
      <h4>Octopus events</h4>
      {octopus?.state === 'available' ? <>
        {octopus.events.length > 0
          ? <p className="next-event"><strong>Next: {EVENT_LABEL[octopus.events[0].kind]}</strong> · {when(octopus.events[0])}</p>
          : <p className="next-event">No upcoming events. Join a Saving Session, Power Down or Happy Hour in the Octopus app and it shows here within half an hour.</p>}
        {octopus.events.length > 1 && <ul>{octopus.events.slice(1).map(event => <li key={event.kind + event.start}><span>{EVENT_LABEL[event.kind]} · {when(event)}</span></li>)}</ul>}
        <p className="muted">Read from your Octopus account{octopus.checked_at ? `, last checked ${clock(octopus.checked_at)}` : ''}. The plan runs the house from the battery during a saving event, and charges and pre-heats in a Happy Hour.</p>
      </> : <p className="muted">{octopus?.state === 'not_connected'
        ? 'Connect your Octopus account in Settings and the Saving Sessions, Power Downs and Happy Hours you join show here automatically. Until then, add them by hand.'
        : octopus?.state === 'waiting' ? 'Checking your Octopus account for events. You can add one by hand in the meantime.'
        : octopus?.state === 'unavailable' ? 'Octopus did not return your events, usually because the account is not signed up to Octoplus. Add events you have joined by hand.'
        : 'Add Saving Sessions, Power Downs and weekend Happy Hours you have joined.'}</p>}
      {settings.events.length > 0 && <ul>{settings.events.map((event, index) => <li key={event.start + index}>
        <span>{EVENT_LABEL[event.kind]} · {when(event)} · added by you</span>
        <button type="button" className="text-button" onClick={() => removeEvent(index)}>Remove</button></li>)}</ul>}
      {octopus?.state !== 'available' && <>
        <div className="plan-fields event-fields">
          <label>Event<select value={eventKind} onChange={e => setEventKind(e.target.value as OctopusEvent['kind'])}>
            <option value="happy_hour">{EVENT_LABEL.happy_hour}</option><option value="saving_session">{EVENT_LABEL.saving_session}</option></select></label>
          <label>Starts<input type="datetime-local" step={1800} value={eventStart} min={localInput(new Date().toISOString())} onChange={e => setEventStart(e.target.value)} /></label>
          <label>Hours<select value={eventHours} onChange={e => setEventHours(Number(e.target.value))}>{[0.5, 1, 1.5, 2, 3].map(h => <option key={h} value={h}>{h}</option>)}</select></label>
        </div>
        <button type="button" className="secondary-button" disabled={!eventStart || saving} onClick={addEvent}>Add event</button>
      </>}
    </div>
  </section>
}

const BATTERY_LABEL: Record<string, string> = { charge: 'Charge', hold: 'Hold', cover: 'Run house', export: 'Export', none: '—' }
const HEAT_LABEL: Record<string, string> = { preheat: 'Pre-heat', hold: 'Hold', coast: 'Coast', precool: 'Pre-cool', setback: 'Night', off: 'Off', event: 'Coast' }

function priceClass(s: Slot) {
  if (s.event) return `level-${s.event}`
  if (s.level === 'cheap' && s.reliable === false) return 'level-opportunistic'
  return `level-${s.level}`
}

function Timeline({ slots }: { slots: Slot[] }) {
  const maxSolar = Math.max(0.01, ...slots.map(s => s.solar_kwh))
  const heatClass = (s: Slot) => s.heating.action === 'hold' && s.heating.setpoint_c !== null ? 'heat-hold' : `heat-${s.heating.action}`
  const rows: [string, (s: Slot) => [string, string, object?]][] = [
    ['Price', s => [priceClass(s), s.import_pence === null ? 'No price' : `${s.import_pence.toFixed(1)}p${s.reliable === false ? ' (smart-charge slot, may move)' : ''}`]],
    ['Battery', s => [`battery-${s.battery.mode}`, BATTERY_LABEL[s.battery.mode] ?? s.battery.mode]],
    ['Charge', s => ['soc', s.battery.soc_pct === null ? '—' : `${s.battery.soc_pct}%`, { '--soc': `${s.battery.soc_pct ?? 0}%` }]],
    ['Heating', s => [heatClass(s), `${HEAT_LABEL[s.heating.action] ?? s.heating.action}${s.heating.setpoint_c !== null ? ` ${s.heating.setpoint_c.toFixed(1)}°` : ''}`]],
    ['Hot water', s => [s.hot_water ? 'hot-water-on' : 'hot-water-off', s.hot_water ? 'Heat' : '']],
    ['EV', s => [(s.ev_kwh ?? 0) > 0 ? 'ev-on' : 'ev-off', (s.ev_kwh ?? 0) > 0 ? `${s.ev_kwh?.toFixed(1)} kWh` : '']],
    ['Solar', s => ['solar', `${s.solar_kwh.toFixed(2)} kWh`, { opacity: 0.12 + 0.88 * (s.solar_kwh / maxSolar) }]],
  ]
  const shown = rows.filter(([label]) => label !== 'Charge' || slots.some(s => s.battery.soc_pct !== null))
    .filter(([label]) => label !== 'EV' || slots.some(s => (s.ev_kwh ?? 0) > 0))
    .filter(([label]) => label !== 'Solar' || slots.some(s => s.solar_kwh > 0))
  const step = slots.length > 48 ? 16 : 8
  const hours = slots.length / 2
  return <div className="plan-timeline" role="img" style={{ '--slots': slots.length } as CSSProperties}
    aria-label={`Next ${hours} hours: price, battery, heating, hot water, EV and solar per half-hour`}>
    {shown.map(([label, cell]) => <div className="timeline-row" key={label}><span className="timeline-label">{label}</span>
      <div className="timeline-cells">{slots.map(slot => { const [css, title, style] = cell(slot); return <i key={slot.start} className={css} style={style as CSSProperties} title={`${clock(slot.start)} ${title}`} /> })}</div></div>)}
    <div className="timeline-row"><span className="timeline-label" />
      <div className="timeline-axis" style={{ gridTemplateColumns: `repeat(${Math.ceil(slots.length / step)}, 1fr)` }}>{slots.filter((_, i) => i % step === 0).map(slot => <span key={slot.start}>{clock(slot.start)}</span>)}</div></div>
    <ul className="timeline-key" aria-hidden="true">
      <li><i className="level-cheap" />Cheap</li><li><i className="level-opportunistic" />Smart-charge slot</li><li><i className="battery-charge" />Charge</li>
      <li><i className="battery-cover" />Battery runs house</li><li><i className="heat-preheat" />Pre-heat</li><li><i className="heat-coast" />Coast</li><li><i className="hot-water-on" />Hot water</li>
    </ul>
  </div>
}

export function PracticePlan({ refresh = 0 }: { refresh?: number }) {
  const [plan, setPlan] = useState<Plan | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true; setError('')
    readData('/api/v1/plan').then(value => { if (active) setPlan(value) }).catch(() => { if (active) setError('Could not load the plan. Try again shortly.') })
    return () => { active = false }
  }, [refresh])
  if (error && !plan) return <section className="card" role="alert">{error}</section>
  if (!plan) return <section className="card" role="status">Working out the plan for the next 24 hours…</section>
  if (!plan.available) return <section className="card practice-plan"><h3>Plan for the next 24 hours</h3><p>{plan.message}</p></section>
  const { summary } = plan
  const v2 = plan.engine === 'v2'
  const hours = Math.round(plan.slots.length / 2)
  return <section className="card practice-plan" aria-labelledby="practice-plan-heading">
    <div className="plan-heading"><h3 id="practice-plan-heading">Plan for the next {hours || 24} hours</h3>{plan.control?.battery === 'live' ? <span className="practice-pill live">Battery control on</span> : <span className="practice-pill">Practice mode</span>}</div>
    <p className="muted">{plan.message}</p>
    {!plan.settings_saved && <p className="plan-hint">Using a 20.5° target until you save your own above.</p>}
    {v2 && <PlanSummary plan={plan as unknown as V2Plan} />}
    {!v2 && <div className="plan-totals">
      <div><span>Expected cost</span><strong>{money(summary.cost_gbp)}</strong><small>{summary.import_kwh.toFixed(1)} kWh from the grid</small></div>
      <div><span>Without planning</span><strong>{money(summary.baseline_gbp)}</strong><small>{summary.baseline}</small></div>
      <div className={summary.saving_gbp > 0 ? 'saving' : ''}><span>Saving</span><strong>{money(summary.saving_gbp)}</strong><small>Estimate for the next 24 hours</small></div>
    </div>}
    <p className="plan-season"><b>{plan.season === 'off' ? 'No heating or cooling needed.' : plan.season === 'cooling' ? 'Cooling.' : 'Heating.'}</b> {plan.season_reason}
      {plan.comfort && ` Rooms are ${plan.comfort.room_c.toFixed(1)}° now, ${plan.comfort.state === 'comfortable' ? 'within' : plan.comfort.state === 'cool' ? 'below' : 'above'} your ${plan.comfort.target_c.toFixed(1)}° ± ${plan.comfort.band_c}° band.`}</p>
    <h4>What it would do</h4>
    <ol className="plan-actions">{plan.highlights.map(action => <li key={action.kind + action.start} className={`plan-action kind-${action.kind}`}>
      <span className="suggestion-icon" aria-hidden="true">{ICON[action.kind] ?? '•'}</span>
      <div><b>{action.title}</b> <span className="plan-when">{action.when}</span><p>{action.reason}</p></div></li>)}
      {!plan.highlights.length && <li className="plan-action"><div><b>Nothing to change.</b><p>Hold the target and run the house from the battery when it has charge.</p></div></li>}
    </ol>
    <Timeline slots={plan.slots} />
    {v2 && <PlanDecisions plan={plan as unknown as V2Plan} />}
    <details className="plan-more"><summary>What it would send ({plan.would_send.length}), not sent in practice mode</summary>
      <ul className="would-send">{plan.would_send.map(command => <li key={command.summary}>{command.summary} <span className="sim-tag">Not sent</span></li>)}</ul>
    </details>
    <details className="plan-more"><summary>Half-hour by half-hour</summary>
      <div className="plan-table-wrap"><table className="plan-table"><thead><tr><th>Time</th><th>Price</th><th>Outside</th><th>Battery</th><th>Rooms</th><th>Why</th></tr></thead>
        <tbody>{plan.slots.map(slot => <tr key={slot.start}><td>{clock(slot.start)}</td><td>{slot.import_pence === null ? '—' : `${slot.import_pence.toFixed(1)}p`}{slot.event ? ' ★' : ''}</td>
          <td>{slot.outdoor_c === null ? '—' : `${slot.outdoor_c.toFixed(0)}°`}</td>
          <td>{BATTERY_LABEL[slot.battery.mode] ?? slot.battery.mode}{slot.battery.soc_pct !== null ? ` → ${slot.battery.soc_pct}%` : ''}</td>
          <td>{HEAT_LABEL[slot.heating.action] ?? slot.heating.action}{slot.heating.setpoint_c !== null ? ` ${slot.heating.setpoint_c.toFixed(1)}°` : ''}{slot.hot_water ? ' + hot water' : ''}</td>
          <td>{slot.reasons.join(' ')}</td></tr>)}</tbody></table></div>
    </details>
    {plan.notes.length > 0 && <ul className="plan-notes">{plan.notes.map(note => <li key={note}>{note}</li>)}</ul>}
    {v2 && <p className="plan-baseline"><small>Compared with: {summary.baseline} Both use the same forecasts and starting battery charge.</small></p>}
    {v2 && (plan as any).house_model?.heat_loss_w_per_k != null ? <small>House model: heat loss about {(plan as any).house_model.heat_loss_w_per_k} W/K ({(plan as any).house_model.source}), cools with a time constant of about {Math.round((plan as any).house_model.time_constant_h)} hours ({(plan as any).house_model.sources?.building_kwh_per_k === 'learned' ? 'learned' : 'from the thermal mass you chose'}). Planned {clock(plan.generated_at)}; updates every half-hour and when Octopus changes a slot.</small> :
    <small>House model: {plan.house_model.kwh_per_degree_day.toFixed(1)} kWh of heat pump electricity per degree day, {plan.house_model.source === 'measured' ? `learnt from ${plan.house_model.days_used} days of Vaillant readings` : 'a typical figure for now'}. Planned {clock(plan.generated_at)}; updates every half-hour.</small>}
  </section>
}

const STATE_LABEL: Record<string, string> = {
  queued: 'Waiting to send', sent: 'Sent, waiting for the inverter', acknowledged: 'Done, read back from the inverter',
  not_confirmed: 'Sent, not read back', failed: 'Failed', manual_change: 'Not sent: changed outside lifnaEnergy',
  expired: 'Expired before it could be sent', cancelled: 'Cancelled', superseded: 'Replaced by a newer plan',
}
function commandTitle(command: Command) {
  if (command.action === 'set_charge_slot') return `Charge slot ${command.params.start}–${command.params.finish} up to ${command.params.target_pct}%`
  if (command.action === 'force_export') return `Export from the battery for ${command.params.minutes} minutes`
  if (command.action === 'restore_snapshot') return 'Restore your saved battery settings'
  return command.action
}

export function BatteryControl({ onChanged }: { onChanged?: () => void }) {
  const [control, setControl] = useState<Control | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [agreed, setAgreed] = useState(false)
  const load = () => readData('/api/v1/control').then(setControl).catch(() => setError('Could not load battery control. Try again shortly.'))
  useEffect(() => { load() }, [])
  const send = async (path: string, method: string, body?: object) => {
    if (busy) return
    setBusy(true); setError('')
    try {
      const response = await fetch(path, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      const result = await response.json()
      if (!response.ok) { setError(typeof result.detail === 'string' ? result.detail : 'That did not work. Try again.'); return }
      setControl(result); setAgreed(false); onChanged?.()
    } catch { setError('The server could not be reached. Try again.') } finally { setBusy(false) }
  }
  if (!control?.gate) return <section className="card battery-control">{error ? <p role="alert">{error}</p> : <p role="status">Loading battery control…</p>}</section>
  const { gate } = control
  const seen = (iso: string | null) => iso ? `last ${clock(iso)}` : 'not yet'
  const checks: [boolean, string][] = [
    [gate.checks.server, control.live_commands_allowed ? 'The server allows live control' : gate.local ? 'Allow battery control is off in the app’s Configuration tab in Home Assistant' : 'The server does not allow live control yet (ALLOW_LIVE_COMMANDS)'],
    [gate.checks.agent, gate.local ? (gate.checks.agent ? 'This app can reach GivTCP’s controls' : 'This app can’t control the battery yet') : `lifnaEnergy in Home Assistant is checking in (${seen(gate.agent_last_seen)})`],
    [gate.checks.battery, `The battery reading is up to date (${seen(gate.battery_last_seen)})`],
    [gate.checks.enabled, control.battery_enabled ? 'You turned battery control on' : 'Battery control is off'],
    [gate.checks.not_paused, control.paused ? control.pause_reason || 'Paused' : 'Not paused'],
  ]
  return <section className="card battery-control" aria-labelledby="battery-control-heading">
    <div className="plan-heading"><h3 id="battery-control-heading">Battery control</h3>
      <span className={`practice-pill ${gate.open ? 'live' : ''}`}>{gate.open ? 'On' : control.paused ? 'Paused' : 'Off'}</span></div>
    <p className="muted">When it's on, lifnaEnergy sets the GivEnergy charge slot and charge target for the next cheap window, and exports from the battery during Octopus saving events you've added. Commands go {gate.local ? 'straight' : 'through lifnaEnergy in Home Assistant'} to GivTCP on your home network, and each one is read back from the inverter. Your current settings are saved before the first change so you can restore them.</p>
    <ul className="gate-checks">{checks.map(([ok, text]) => <li key={text} className={ok ? 'ok' : 'no'}><span aria-hidden="true">{ok ? '✓' : '○'}</span>{text}</li>)}</ul>
    {!gate.open && gate.reason && <p className="plan-hint">{gate.reason}</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {!control.battery_enabled ? <div className="control-enable">
      <label className="check"><input type="checkbox" checked={agreed} onChange={e => setAgreed(e.target.checked)} disabled={!control.live_commands_allowed} />
        I understand lifnaEnergy will change my battery's charge slot and target, and export during saving events I add.</label>
      <button className="primary-button" disabled={busy || !agreed || !control.live_commands_allowed} onClick={() => send('/api/v1/control/battery', 'PUT', { enabled: true, confirm: true })}>Turn on battery control</button>
    </div> : <div className="inline-actions">
      <button className="secondary-button" disabled={busy} onClick={() => send('/api/v1/control/pause', 'PUT', { paused: !control.paused })}>{control.paused ? 'Resume' : 'Pause'}</button>
      <button className="secondary-button" disabled={busy} onClick={() => send('/api/v1/control/battery', 'PUT', { enabled: false })}>Turn off</button>
    </div>}
    {control.snapshot_taken_at && <p><button className="text-button" disabled={busy || !control.live_commands_allowed} onClick={() => send('/api/v1/control/restore', 'POST')}>Restore the battery settings saved {day(control.snapshot_taken_at)}</button></p>}
    {control.commands.length > 0 && <details className="plan-more" open={control.battery_enabled}><summary>Recent commands</summary>
      <ul className="command-log">{control.commands.slice(0, 10).map(command => <li key={command.id} className={`state-${command.state}`}>
        <b>{commandTitle(command)}</b> <span>{STATE_LABEL[command.state] ?? command.state}</span>
        <small>{day(command.created_at)} {clock(command.created_at)}{command.detail ? ` · ${command.detail}` : ''}</small></li>)}</ul>
    </details>}
  </section>
}

export function ComfortPlanner() {
  const [refresh, setRefresh] = useState(0)
  const bump = () => setRefresh(value => value + 1)
  return <><ComfortTargets onSaved={bump} /><PlanSuggestions refresh={refresh} showApproved onChanged={bump} /><PracticePlan refresh={refresh} /><AdvancedSettings onSaved={bump} /><HeatPumpPerformance /><BatteryControl onChanged={bump} /></>
}
