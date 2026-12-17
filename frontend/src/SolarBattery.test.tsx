// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { EnergyNow, SolarBatteryView, batteryColour, batteryText, gridText, isLive, sourceShares } from './SolarBattery'

const NOW = Date.parse('2026-12-17T18:40:00Z')
const values = { solar_power_w: 1180, battery_soc_pct: 72.4, battery_power_w: -900, grid_power_w: -250, home_power_w: 640, solar_today_kwh: 3.2 }

it('describes battery and grid direction', () => {
  expect(batteryText(1500)).toBe('Discharging 1.50 kW')
  expect(batteryText(-800)).toBe('Charging 800 W')
  expect(batteryText(5)).toBe('Idle')
  expect(gridText(-2100)).toBe('Exporting 2.10 kW')
  expect(gridText(300)).toBe('Importing 300 W')
  expect(gridText(undefined)).toBe('Unavailable')
})

it('counts readings from the last ten minutes as live', () => {
  expect(isLive({ connected: true, observed_at: '2026-12-17T18:31:00Z', stale: false, values }, NOW)).toBe(true)
  expect(isLive({ connected: true, observed_at: '2026-12-17T18:29:00Z', stale: false, values }, NOW)).toBe(false)
  expect(isLive({ connected: false }, NOW)).toBe(false)
})

it('shows live grid, solar, battery, home and the flow', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<SolarBatteryView now={NOW} data={{ connected: true, observed_at: '2026-12-17T18:39:00Z', stale: false, values }} />))
  expect(host.textContent).toContain('Live')
  expect(host.textContent).toContain('1.18 kW')
  expect(host.textContent).toContain('72%')
  expect(host.textContent).toContain('Battery · 900 W in')
  expect(host.textContent).toContain('Grid · exporting')
  expect(host.querySelector('.node-grid')?.textContent).toContain('250 W')
  expect(host.querySelector('.chip-solar')?.textContent).toBe('Solar3.2 kWh')
  // 640 W home use, all of it from 1.18 kW of solar.
  expect(host.querySelector('.source-split')?.textContent).toContain('Solar 100%')
  // Solar flows to the home, the home charges the battery and exports to the grid.
  expect(host.querySelectorAll('.energy-flow-line.active').length).toBe(3)
  expect(host.querySelector('svg')?.getAttribute('aria-label')).toContain('grid exporting 250 w')
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it('leads with GivEnergy when live and keeps the Home Mini behind a button', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const fetch = vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () =>
    url.includes('/day') ? { date: '2026-12-17', from: '2026-12-17T00:00:00Z', to: '2026-12-18T00:00:00Z', available: false, points: [], totals: {}, first_date: null }
      : url.includes('solar-battery') ? { connected: true, observed_at: new Date().toISOString(), stale: false, values } : {} }))
  vi.stubGlobal('fetch', fetch)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<EnergyNow />))
  expect(host.textContent).toContain('GivEnergy inverter')
  expect(host.textContent).toContain('Show Octopus Home Mini readings')
  expect(host.textContent).toContain('Energy through the day')
  expect(fetch.mock.calls.some(([url]) => String(url).includes('octopus'))).toBe(false)
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it('falls back to the Home Mini when GivEnergy is not connected', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () =>
    url.includes('solar-battery') ? { connected: false } : { fresh: false, state: 'stale', series: [] } })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<EnergyNow />))
  expect(host.textContent).toContain('Octopus Home Mini · grid activity only')
  expect(host.textContent).toContain('Connect GivEnergy')
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

const DAY = { date: '2026-12-17', from: '2026-12-17T00:00:00+00:00', to: '2026-12-18T00:00:00+00:00', available: true, first_date: '2026-12-16',
  points: [{ at: '2026-12-17T12:00:00+00:00', solar_power_w: 1500, home_power_w: 600, grid_power_w: -400, battery_power_w: -500, battery_soc_pct: 60 },
           { at: '2026-12-17T12:05:00+00:00', solar_power_w: 1200, home_power_w: 700, grid_power_w: 0, battery_power_w: -500, battery_soc_pct: 62 }],
  totals: { solar_today_kwh: 1.2, import_today_kwh: 16.8 } }

it('draws the day and moves between days', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const { DayEnergyView } = await import('./SolarBattery')
  const onDay = vi.fn()
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<DayEnergyView data={DAY} onDay={onDay} today="2026-12-17" />))
  expect(host.querySelectorAll('svg.day-energy-chart path').length).toBe(5)
  expect(host.textContent).toContain('16.8 kWh')
  const [previous, next] = Array.from(host.querySelectorAll('.day-nav button')) as HTMLButtonElement[]
  expect(next.disabled).toBe(true)
  await act(async () => previous.click())
  expect(onDay).toHaveBeenCalledWith('2026-12-16')
  await act(async () => root.render(<DayEnergyView data={{ ...DAY, date: '2026-12-16', available: false, points: [], totals: {} }} onDay={onDay} today="2026-12-17" />))
  expect(host.textContent).toContain('No GivEnergy readings')
  expect((host.querySelector('.day-nav button') as HTMLButtonElement).disabled).toBe(true)  // first day with readings
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it('splits home power by source, solar first', () => {
  expect(sourceShares({ solar_power_w: 500, battery_power_w: 1000, grid_power_w: 500, home_power_w: 2000 })).toEqual([
    { key: 'solar', label: 'Solar', pct: 25 }, { key: 'battery', label: 'Battery', pct: 50 }, { key: 'grid', label: 'Grid', pct: 25 }])
  expect(sourceShares({ grid_power_w: 3840, home_power_w: 3800 })).toEqual([{ key: 'grid', label: 'Grid', pct: 100 }])
  expect(sourceShares({ home_power_w: 5 })).toEqual([])
})

it('colours the battery by charge', () => {
  expect(batteryColour(4)).toBe('#ef4444')
  expect(batteryColour(46)).toBe('#f59e0b')
  expect(batteryColour(80)).toBe('#10b981')
})
