import { expect, it } from 'vitest'
import { heatPumpSource, solarSource } from './EnergyDashboard'

it('fills heat pump and solar from measured readings', () => {
  expect(heatPumpSource({ connected: true, electric_kwh: 12.34, cop: 3.6, cost_gbp: 3.1, unpriced_kwh: 0 })).toEqual(['£3.10', '12.3 kWh · COP 3.6'])
  expect(heatPumpSource({ connected: true, electric_kwh: 2, cop: null, cost_gbp: null, unpriced_kwh: 2 })[0]).toBe('Unpriced')
  expect(heatPumpSource({ connected: false })[0]).toBe('Unavailable')
  expect(solarSource({ connected: true, generated_kwh: 4, self_used_kwh: 3, avoided_gbp: 0.9, unpriced_kwh: 0.5 })).toEqual(['£0.90 +', '3.0 kWh of 4.0 kWh used at home'])
  expect(solarSource({ connected: false })[1]).toContain('GivEnergy')
})
