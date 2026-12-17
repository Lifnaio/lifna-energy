// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { EnergyNow, SolarBatteryView, batteryText, gridText, isLive } from './SolarBattery'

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
  expect(host.textContent).toContain('Charging 900 W')
  expect(host.querySelector('.grid-export')?.textContent).toContain('250 W')
  expect(host.querySelector('.grid-import')?.textContent).toContain('0 W')
  expect(host.textContent).toContain('solar 3.2 kWh')
  // Solar flows to the home, the home charges the battery and exports to the grid.
  expect(host.querySelectorAll('.energy-flow-line.active').length).toBe(3)
  expect(host.querySelector('svg')?.getAttribute('aria-label')).toContain('grid exporting 250 w')
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})

it('leads with GivEnergy when live and keeps the Home Mini behind a button', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const fetch = vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () =>
    url.includes('solar-battery') ? { connected: true, observed_at: new Date().toISOString(), stale: false, values } : {} }))
  vi.stubGlobal('fetch', fetch)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<EnergyNow />))
  expect(host.textContent).toContain('GivEnergy inverter')
  expect(host.textContent).toContain('Show Octopus Home Mini readings')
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
