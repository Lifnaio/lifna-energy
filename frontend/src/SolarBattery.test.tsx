// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { SolarBatteryView, batteryText, gridText } from './SolarBattery'

it('describes battery and grid direction', () => {
  expect(batteryText(1500)).toBe('Discharging 1.50 kW')
  expect(batteryText(-800)).toBe('Charging 800 W')
  expect(batteryText(5)).toBe('Idle')
  expect(gridText(-2100)).toBe('Exporting 2.10 kW')
  expect(gridText(300)).toBe('Importing 300 W')
  expect(gridText(undefined)).toBe('Unavailable')
})

it('shows live solar, battery and today totals', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<SolarBatteryView data={{ connected: true, observed_at: '2026-12-17T17:40:00Z', stale: false,
    values: { solar_power_w: 1180, battery_soc_pct: 72.4, battery_power_w: -900, grid_power_w: -250, home_power_w: 640, solar_today_kwh: 3.2 } }} />))
  expect(host.textContent).toContain('1.18 kW')
  expect(host.textContent).toContain('72%')
  expect(host.textContent).toContain('Charging 900 W')
  expect(host.textContent).toContain('Exporting 250 W')
  expect(host.textContent).toContain('solar 3.2 kWh')
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
})
