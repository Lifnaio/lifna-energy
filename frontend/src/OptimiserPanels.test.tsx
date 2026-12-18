// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { HeatPumpPerformance, PlanDecisions, PlanSummary, type V2Plan } from './OptimiserPanels'

afterEach(() => vi.unstubAllGlobals())

const plan: V2Plan = {
  engine: 'v2', confidence: 0.62,
  summary: { cost_gbp: 5.73, baseline_gbp: 7.13, saving_gbp: 1.4, stored_energy_adjustment_gbp: 0, import_kwh: 28.1, export_kwh: 0,
    soc_at_end_of_cheap_pct: 100, cheap_ends_at: '2026-12-18T05:30:00+00:00', battery_depleted_at: '2026-12-18T10:30:00+00:00',
    room_min_c: 19.9, room_max_c: 20.0, heating_hours: 23.5, target_changes: 0, baseline: 'Steady heating.' },
  validation: { eligible: true, status: 'warnings', findings: [{ severity: 'warning', code: 'battery_feasibility', message: 'Asking for 100% but only about 61% is achievable.', at: null }] },
  decisions: [{ kind: 'heating', code: 'skip_short_slot', text: 'Skipping the extra cheap slot at 06:00–06:30 for heating, to avoid unnecessary heating target changes.' }],
  battery_windows: [{ when: '04:00–04:30', required_pct: 90, target_pct: 100, achievable_pct: 61, feasible: false, reason: '' }],
  cycling: { predicted: { risk: 'low', text: 'Long steady runs expected.', source: 'predicted' }, observed: null },
}

it('summarises the plan without presenting a charge request as a promise', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<><PlanSummary plan={plan} /><PlanDecisions plan={plan} /></>))
  const text = host.textContent ?? ''
  expect(text).toContain('£1.40')
  expect(text).toContain('Battery when cheap power ends100%')
  expect(text).toContain('05:30')
  expect(text).toContain('10:30')
  expect(text).toContain('19.9–20.0°')
  expect(text).toContain('62%')
  expect(text).toContain('Passed with notes')
  expect(text).toContain('Skipping the extra cheap slot')
  expect(text).toContain('about 61% is achievable')
  root.unmount()
})

it('shows measured heat pump cycling and names what is unavailable', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => ({
    last_24h: { available: true, hours_covered: 24, starts_per_hour: 1.2, starts_per_day: 28.8, average_runtime_min: 38, duty_cycle: 0.76, resets: 0, gaps: 0 },
    last_7d: { available: true, hours_covered: 160, starts_per_hour: 1.1, starts_per_day: 26, average_runtime_min: 40, duty_cycle: 0.7, resets: 0, gaps: 1 },
    trend: [{ day: '2026-12-17', starts_per_hour: 1.2, average_runtime_min: 38 }], assessment: { risk: 'low', text: '1.2 starts an hour on average.' },
    cop: { heating: 3.9, hot_water: null }, thresholds: { investigate_starts_per_hour: 3, preferred_runtime_min: 30 },
    unavailable: { short_cycles: 'Needs per-cycle telemetry.' }, note: 'Counters are read every 10–15 minutes.' }) })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<HeatPumpPerformance />))
  const text = host.textContent ?? ''
  expect(text).toContain('1.2')
  expect(text).toContain('38 min')
  expect(text).toContain('76%')
  expect(text).toContain('3.90')
  expect(text).toContain('Hot water COPNot available')
  expect(text).toContain('Short cycles')
  root.unmount()
})
