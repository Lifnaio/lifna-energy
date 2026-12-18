import { useEffect, useState, type ReactNode } from 'react'

// Optional questions asked while setting up the home. The answers are saved as notes for the energy
// assistant (see /api/v1/onboarding/household). They change nothing on their own: the plan and devices
// only change once the household approves a suggestion.

export type HouseholdAnswers = {
  home_daytime?: 'usually_home' | 'out_weekdays' | 'varies'
  out_from?: string; out_to?: string; wake_time?: string; bed_time?: string
  secondary_heat?: 'none' | 'log_burner' | 'open_fire' | 'other'
  secondary_heat_room?: string; secondary_heat_from?: string; secondary_heat_to?: string
  cold_rooms?: string
  feels?: 'cold' | 'heat' | 'neither'
  showers_per_day?: number; baths_per_week?: number
  hot_water_busy?: 'morning' | 'evening' | 'both' | 'spread'
  cooling?: 'none' | 'heat_pump' | 'air_con' | 'would_like'
  thermostats?: string[]; thermostats_held_open?: boolean
  devices?: string[]; other_devices?: string
  anything_else?: string
}

const THERMOSTATS: [string, string][] = [['vaillant', 'Vaillant controls'], ['meross', 'Meross'], ['hive', 'Hive'], ['nest', 'Nest'], ['tado', 'tado'], ['trvs', 'Radiator valves (TRVs)']]
// Which answers belong to each question, so the counter counts questions rather than fields.
const QUESTIONS: (keyof HouseholdAnswers)[][] = [['home_daytime', 'out_from', 'out_to'], ['wake_time', 'bed_time'], ['secondary_heat', 'secondary_heat_room', 'secondary_heat_from', 'secondary_heat_to'], ['cold_rooms'], ['feels'], ['showers_per_day', 'baths_per_week', 'hot_water_busy'], ['cooling'], ['thermostats', 'thermostats_held_open'], ['devices', 'other_devices'], ['anything_else']]
const DEVICES: [string, string][] = [['cylinder', 'Hot water cylinder'], ['solar', 'Solar panels'], ['home_battery', 'Home battery'], ['ev_charger', 'EV charger']]

/** Drop empty answers so unanswered questions are left out rather than saved as blanks. */
export function answered(answers: HouseholdAnswers): HouseholdAnswers {
  return Object.fromEntries(Object.entries(answers).filter(([, value]) => value !== undefined && value !== '' && !(Array.isArray(value) && value.length === 0))) as HouseholdAnswers
}

export async function loadHouseholdAnswers(): Promise<HouseholdAnswers> {
  try { const response = await fetch('/api/v1/onboarding/household'); return response.ok ? ((await response.json()).answers ?? {}) : {} } catch { return {} }
}

export async function saveHouseholdAnswers(answers: HouseholdAnswers): Promise<boolean> {
  const response = await fetch('/api/v1/onboarding/household', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(answered(answers)) })
  return response.ok
}

function Choices<T extends string>({ label, value, options, onChange }: { label: string; value?: T; options: [T, string][]; onChange: (value?: T) => void }) {
  return <div className="question-choices" role="group" aria-label={label}>{options.map(([id, text]) => <button type="button" key={id} className={value === id ? 'selected' : ''} aria-pressed={value === id} onClick={() => onChange(value === id ? undefined : id)}>{text}</button>)}</div>
}

function Many({ label, value = [], options, onChange }: { label: string; value?: string[]; options: [string, string][]; onChange: (value: string[]) => void }) {
  return <div className="question-choices" role="group" aria-label={label}>{options.map(([id, text]) => { const on = value.includes(id); return <button type="button" key={id} className={on ? 'selected' : ''} aria-pressed={on} onClick={() => onChange(on ? value.filter(item => item !== id) : [...value, id])}>{text}</button> })}</div>
}

function Question({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return <fieldset className="household-question"><legend>{title}</legend>{hint && <small>{hint}</small>}{children}</fieldset>
}

function Time({ label, value, onChange }: { label: string; value?: string; onChange: (value?: string) => void }) {
  return <label>{label}<input type="time" value={value ?? ''} onChange={event => onChange(event.target.value || undefined)} /></label>
}

function Count({ label, value, max, onChange }: { label: string; value?: number; max: number; onChange: (value?: number) => void }) {
  return <label>{label}<input type="number" inputMode="numeric" min={0} max={max} value={value ?? ''} onChange={event => { const n = event.target.value === '' ? undefined : Math.max(0, Math.min(max, Math.round(Number(event.target.value)))); onChange(Number.isFinite(n) ? n : undefined) }} /></label>
}

function Text({ label, value, max, placeholder, onChange }: { label: string; value?: string; max: number; placeholder?: string; onChange: (value?: string) => void }) {
  return <label>{label}<input value={value ?? ''} maxLength={max} placeholder={placeholder} onChange={event => onChange(event.target.value || undefined)} /></label>
}

export function HouseholdQuestions({ answers, onChange, step, skipped, onSkip }: { answers: HouseholdAnswers; onChange: (answers: HouseholdAnswers) => void; step?: string; skipped: boolean; onSkip: (skipped: boolean) => void }) {
  const set = <K extends keyof HouseholdAnswers>(key: K) => (value: HouseholdAnswers[K]) => onChange({ ...answers, [key]: value })
  const given = answered(answers); const count = QUESTIONS.filter(keys => keys.some(key => key in given)).length
  if (skipped) return <section className="card household-questions"><span className="section-label">{step ? `${step} · Optional` : 'Optional'}</span><h2>About your home</h2><p>Skipped. Nothing from this step will be saved. You can answer these any time in Settings, under Edit household setup.</p><button type="button" className="text-button" onClick={() => onSkip(false)}>Answer now</button></section>
  return <section className="card household-questions">
    <span className="section-label">{step ? `${step} · Optional` : 'Optional'}</span>
    <h2>About your home</h2>
    <p>These help the energy assistant understand how you live, so its suggestions fit your home. Answer as many as you like. Your answers are saved as notes for the assistant. They don't change your plan or any device: you approve each suggestion first.</p>
    <Question title="Is the home usually empty during the day?">
      <Choices label="Daytime" value={answers.home_daytime} onChange={set('home_daytime')} options={[['usually_home', 'Someone is usually home'], ['out_weekdays', 'Empty on weekdays'], ['varies', 'It varies']]} />
      {answers.home_daytime === 'out_weekdays' && <div className="question-row"><Time label="Out from" value={answers.out_from} onChange={set('out_from')} /><Time label="Back by" value={answers.out_to} onChange={set('out_to')} /></div>}
    </Question>
    <Question title="When do you usually get up and go to bed?">
      <div className="question-row"><Time label="Get up" value={answers.wake_time} onChange={set('wake_time')} /><Time label="Bedtime" value={answers.bed_time} onChange={set('bed_time')} /></div>
    </Question>
    <Question title="Do you have a log burner or another heat source?">
      <Choices label="Other heat source" value={answers.secondary_heat} onChange={set('secondary_heat')} options={[['none', 'No'], ['log_burner', 'Log burner'], ['open_fire', 'Open fire'], ['other', 'Something else']]} />
      {answers.secondary_heat && answers.secondary_heat !== 'none' && <div className="question-row"><Text label="Which room?" value={answers.secondary_heat_room} max={60} placeholder="e.g. Living room" onChange={set('secondary_heat_room')} /><Time label="Usually lit from" value={answers.secondary_heat_from} onChange={set('secondary_heat_from')} /><Time label="Until" value={answers.secondary_heat_to} onChange={set('secondary_heat_to')} /></div>}
    </Question>
    <Question title="Are there rooms that run cold?">
      <Text label="Rooms" value={answers.cold_rooms} max={200} placeholder="e.g. Back bedroom, bathroom" onChange={set('cold_rooms')} />
    </Question>
    <Question title="Does anyone feel the cold or the heat?">
      <Choices label="Feels the cold or heat" value={answers.feels} onChange={set('feels')} options={[['cold', 'Feels the cold'], ['heat', 'Feels the heat'], ['neither', 'Neither']]} />
    </Question>
    <Question title="How do you use hot water?">
      <div className="question-row"><Count label="Showers a day" value={answers.showers_per_day} max={20} onChange={set('showers_per_day')} /><Count label="Baths a week" value={answers.baths_per_week} max={30} onChange={set('baths_per_week')} /></div>
      <Choices label="Busiest time for hot water" value={answers.hot_water_busy} onChange={set('hot_water_busy')} options={[['morning', 'Mostly mornings'], ['evening', 'Mostly evenings'], ['both', 'Both'], ['spread', 'Through the day']]} />
    </Question>
    <Question title="Do you cool the home in summer?">
      <Choices label="Cooling" value={answers.cooling} onChange={set('cooling')} options={[['none', 'No'], ['heat_pump', 'With the heat pump'], ['air_con', 'Air con or fans'], ['would_like', "I'd like to"]]} />
    </Question>
    <Question title="Which thermostats and controls do you have?" hint="Choose all that apply.">
      <Many label="Thermostats" value={answers.thermostats} onChange={set('thermostats')} options={THERMOSTATS} />
      <label className="question-check"><input type="checkbox" checked={answers.thermostats_held_open === true} onChange={event => set('thermostats_held_open')(event.target.checked || undefined)} />Some thermostats are left turned up high so their valves stay open</label>
    </Question>
    <Question title="Any other energy devices?" hint="Choose all that apply.">
      <Many label="Devices" value={answers.devices} onChange={set('devices')} options={DEVICES} />
      <Text label="Anything else" value={answers.other_devices} max={120} placeholder="e.g. Heated towel rail, hot tub" onChange={set('other_devices')} />
    </Question>
    <Question title="Anything else the assistant should know?">
      <Text label="In your own words" value={answers.anything_else} max={280} placeholder="e.g. We work from home on Mondays and Fridays" onChange={set('anything_else')} />
    </Question>
    <div className="household-footer"><small>{count === 0 ? 'Nothing answered yet.' : `${count} of ${QUESTIONS.length} questions answered.`}</small><button type="button" className="text-button" onClick={() => onSkip(true)}>Skip these questions</button></div>
  </section>
}

/** Load saved answers once, for editing setup from Settings. */
export function useHouseholdAnswers(): [HouseholdAnswers, (answers: HouseholdAnswers) => void] {
  const [answers, setAnswers] = useState<HouseholdAnswers>({})
  useEffect(() => { let active = true; loadHouseholdAnswers().then(saved => { if (active) setAnswers(current => Object.keys(current).length ? current : saved) }); return () => { active = false } }, [])
  return [answers, setAnswers]
}
