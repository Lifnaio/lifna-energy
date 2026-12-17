// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { ComfortSummary, type Advice } from './ComfortSummary'

const advice: Advice = {
  comfort: { state: 'cool', temperature_c: 19.4, target_c: 20.5, outdoor_c: 3, season: 'heating', message: '1.1° below your 20.5° target.' },
  cost: { available: true, net_gbp: 3.21, import_gbp: 2.8, standing_gbp: 0.51, export_gbp: 0.1, import_kwh: 15.8, complete: false },
  price: { current_pence: 27, level: 'peak', cheap_label: '23:30–05:30', cheap_pence: 7 },
  suggestions: [
    { id: 'a', category: 'battery', priority: 1, title: 'Charge the battery to 100% in the 23:30–05:30 slot', detail: 'x', when: '23:30–05:30', saving_gbp: 1.98 },
    { id: 'b', category: 'heating', priority: 2, title: 'Heat hot water in the cheap slot', detail: 'y' },
    { id: 'c', category: 'solar', priority: 3, title: 'Run the washing at midday', detail: 'z' },
    { id: 'd', category: 'octopus', priority: 4, title: 'Join Saving Sessions', detail: 'w', url: 'https://octopus.energy/saving-sessions/' },
  ],
  advisory: 'Suggestions only.',
}

afterEach(() => vi.unstubAllGlobals())

it('answers comfort, cost and price, then lists suggestions', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => advice })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<ComfortSummary />))
  const text = host.textContent ?? ''
  expect(text).toContain('19.4°')
  expect(text).toContain('A little cool')
  expect(text).toContain('£3.21')
  expect(text).toContain('27.0p')
  expect(text).toContain('Peak rate')
  expect(text).toContain('Cheapest 23:30–05:30 at 7.0p')
  expect(text).toContain('Charge the battery to 100%')
  expect(text).toContain('Worth about £1.98 a day')
  expect(text).not.toContain('Join Saving Sessions')
  const more = [...host.querySelectorAll('button')].find(button => button.textContent === 'Show 1 more')!
  await act(async () => more.click())
  expect(host.textContent).toContain('Join Saving Sessions')
  root.unmount()
})

it('shows dashes and a reason when nothing is connected', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ ...advice, comfort: { state: 'unknown', message: 'Connect your heat pump to see room temperatures.' }, cost: { available: false, message: 'Not yet.' }, price: null, suggestions: [] }) })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<ComfortSummary />))
  expect(host.textContent).toContain('Connect your heat pump')
  expect(host.textContent).toContain('Octopus prices aren’t available yet')
  expect(host.textContent).not.toContain('Suggestions')
  root.unmount()
})

it('says when today’s figure is live from the Home Mini', async () => {
  const { CostTile } = await import('./ComfortSummary')
  const { renderToStaticMarkup } = await import('react-dom/server')
  const html = renderToStaticMarkup(<CostTile cost={{ available: true, net_gbp: 4.12, import_gbp: 3.67, standing_gbp: 0.45, export_gbp: 0, import_kwh: 19.08, complete: true, source: 'home_mini', live_kwh: 16.6 }} />)
  expect(html).toContain('19.1 kWh imported')
  expect(html).toContain('16.6 kWh is live from your Octopus Home Mini until smart meter readings arrive')
})
