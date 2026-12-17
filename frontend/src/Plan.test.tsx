// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { ComfortPlanner, type ComfortSettings, type Plan } from './Plan'

const settings: ComfortSettings = {
  target_c: 20.5, band_c: 0.5, season: 'auto', cooling_enabled: true, cooling_target_c: 23, setback_enabled: false,
  setback_start: '22:30', setback_end: '06:30', setback_c: 18.5, battery_capacity_kwh: 9.5, battery_max_kw: 3,
  battery_reserve_pct: 10, hot_water_kwh: 2.5, events: [], saved: false,
}
const slot = (hour: number, extra: object = {}) => ({
  start: `2026-12-18T${String(hour).padStart(2, '0')}:00:00+00:00`, end: '', level: 'cheap', event: null, import_pence: 6.6,
  outdoor_c: 3, solar_kwh: 0, load_kwh: 1, battery: { mode: 'charge', target_pct: 100, soc_pct: 60 },
  heating: { action: 'preheat', setpoint_c: 21 }, hot_water: false, cost_gbp: 0.1, reasons: ['Pre-heat.', 'Charge.'], ...extra,
})
const plan: Plan = {
  available: true, mode: 'practice', generated_at: '2026-12-17T20:40:00+00:00', season: 'heating', season_reason: 'It averages 3° outside over the next day.',
  comfort: { room_c: 20.3, target_c: 20.5, band_c: 0.5, state: 'comfortable' },
  summary: { cost_gbp: 8.41, baseline_gbp: 10.85, saving_gbp: 2.44, import_kwh: 41.4, export_kwh: 0, baseline: 'Heats to your target all day.' },
  highlights: [{ kind: 'battery', mode: 'charge', start: '2026-12-17T23:30:00+00:00', end: '2026-12-18T05:30:00+00:00', when: '23:30–05:30', title: 'Charge the battery to 100%', reason: 'Charge to 100% at 6.6p.' }],
  actions: [], slots: [slot(2) as any, slot(3, { hot_water: true }) as any],
  would_send: [{ summary: 'GivEnergy: charge slot 23:30–05:30 up to 100%', state: 'simulated' }],
  house_model: { kwh_per_degree_day: 2.5, source: 'measured', days_used: 30 }, notes: ['Hot water is costed the same in the plan and the baseline.'],
  message: 'Practice mode: this is what lifnaEnergy would do. Nothing is sent to your battery, heat pump or EV charger.', settings_saved: false,
}

afterEach(() => vi.unstubAllGlobals())

it('shows the target, the practice plan and saves a new target', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const calls: [string, any][] = []
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: any) => {
    calls.push([path, init])
    if (path === '/api/v1/plan') return { ok: true, status: 200, json: async () => plan }
    if (init?.method === 'PUT') return { ok: true, status: 200, json: async () => ({ ...JSON.parse(init.body), saved: true }) }
    return { ok: true, status: 200, json: async () => settings }
  }))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<ComfortPlanner />))
  const text = host.textContent ?? ''
  expect(text).toContain('20.5°')
  expect(text).toContain('Practice mode')
  expect(text).toContain('Nothing is sent')
  expect(text).toContain('£8.41')
  expect(text).toContain('£2.44')
  expect(text).toContain('Charge the battery to 100%')
  expect(text).toContain('23:30–05:30')
  expect(text).toContain('GivEnergy: charge slot')
  expect(text).toContain('Not sent')
  expect(text).toContain('Using a 20.5° target until you save')
  const raise = host.querySelector('button[aria-label="Raise the target by half a degree"]') as HTMLButtonElement
  await act(async () => raise.click())
  expect(host.textContent).toContain('21.0°')
  const save = [...host.querySelectorAll('button')].find(b => b.textContent === 'Save comfort target')!
  await act(async () => { save.closest('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })) })
  const put = calls.find(([, init]) => init?.method === 'PUT')!
  expect(JSON.parse(put[1].body).target_c).toBe(21)
  expect(JSON.parse(put[1].body).saved).toBeUndefined()
  expect(host.textContent).toContain('Saved.')
  expect(calls.filter(([path]) => path === '/api/v1/plan').length).toBe(2)
  root.unmount()
})

it('explains when there are no prices', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(async (path: string) => ({ ok: true, status: 200, json: async () => path === '/api/v1/plan'
    ? { available: false, message: 'The planner needs Octopus prices for the next day.' } : settings })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<ComfortPlanner />))
  expect(host.textContent).toContain('needs Octopus prices')
  root.unmount()
})

it('sets band, season, cooling and night settings with the new controls', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  let body: any = null
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: any) => {
    if (path === '/api/v1/plan') return { ok: true, status: 200, json: async () => plan }
    if (init?.method === 'PUT') { body = JSON.parse(init.body); return { ok: true, status: 200, json: async () => ({ ...body, saved: true }) } }
    return { ok: true, status: 200, json: async () => settings }
  }))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<ComfortPlanner />))
  const radio = (text: string) => [...host.querySelectorAll<HTMLButtonElement>('[role="radio"]')].find(b => b.textContent === text)!
  expect(radio('±0.5°').getAttribute('aria-checked')).toBe('true')
  await act(async () => radio('±1°').click())
  await act(async () => radio('Heat').click())
  expect(radio('Heat').getAttribute('aria-checked')).toBe('true')
  expect(host.textContent).toContain('23.0°C')
  await act(async () => (host.querySelector('[aria-label="Raise cooling target"]') as HTMLButtonElement).click())
  const night = [...host.querySelectorAll<HTMLInputElement>('input[role="switch"]')][1]
  await act(async () => night.click())
  expect(host.querySelector('[aria-label="Night starts"]')).not.toBeNull()
  await act(async () => (host.querySelector('[aria-label="Lower night temperature"]') as HTMLButtonElement).click())
  await act(async () => { host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })) })
  expect(body).toMatchObject({ band_c: 1, season: 'heating', cooling_target_c: 23.5, setback_enabled: true, setback_c: 18 })
  await act(async () => root.unmount())
})
