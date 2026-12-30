// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { TopNav } from './Nav'
import { AccountRow, CloudSection, SettingsScreen } from './Settings'

const show = async (node: React.ReactNode, answers: Record<string, unknown> = {}) => {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => path in answers ? { ok: true, status: 200, json: async () => answers[path] } : { ok: false, status: 404, json: async () => ({}) }))
  const host = document.createElement('div')
  await act(async () => { createRoot(host).render(node) })
  await act(async () => { await new Promise(done => setTimeout(done)) })
  return host
}
const HOME = { role: 'home', connected: false }
afterEach(() => { vi.unstubAllGlobals(); history.replaceState(null, '', '/') })

it('marks the open page in the navigation', async () => {
  const host = await show(<TopNav page="Heating" />)
  expect(host.querySelectorAll('a')).toHaveLength(6)
  expect(host.querySelector('[aria-current=page]')!.textContent).toBe('Comfort')
})

it('offers to log out, except where Home Assistant would sign straight back in', async () => {
  const own = await show(<AccountRow />, { '/api/v1/auth/me': { email: 'a@example.com', home_assistant: false } })
  expect(own.querySelector('button')!.textContent).toBe('Log out')
  const ingress = await show(<AccountRow />, { '/api/v1/auth/me': { email: 'a@example.com', home_assistant: true } })
  expect(ingress.textContent).toContain('through Home Assistant')
  expect(ingress.querySelector('button')).toBeNull()
})

it('folds the cloud panels away until one is in use', async () => {
  const idle = await show(<CloudSection />, { '/api/v1/home-sync': HOME, '/api/v1/home-sync/move': { role: 'home', state: 'none' } })
  expect(idle.querySelector('details summary')!.textContent).toContain('Move from the cloud')
  const failed = await show(<CloudSection />, { '/api/v1/home-sync': HOME, '/api/v1/home-sync/move': { role: 'home', state: 'failed', error: 'No answer' } })
  expect(failed.querySelector('details')).toBeNull()
  expect(failed.textContent).toContain('No answer')
  const cloud = await show(<CloudSection />, { '/api/v1/home-sync': { role: 'cloud', paired: false }, '/api/v1/home-sync/move': { role: 'cloud', moved_at: null } })
  expect(cloud.querySelector('details')).toBeNull()
  expect(cloud.textContent).toContain('Move to Home Assistant')
})

const provider = (id: string, name: string) => ({ id, name, category: 'Weather', capabilities: ['forecast'], required_permissions: [] })
const SETTINGS = {
  '/api/v1/home-sync': HOME, '/api/v1/home-sync/move': { role: 'home', state: 'none' }, '/api/v1/auth/me': { email: 'a@example.com' },
  '/api/v1/extensions': [provider('org.example.unused', 'Unused'), provider('org.lifnaenergy.weather.open-meteo', 'Open-Meteo')],
  '/api/v1/weather': { connected: true }, '/api/v1/integrations/octopus/status': { connected: false }, '/api/v1/plugins': { plugins: [] },
}
it('lists integrations with their state, connected ones first', async () => {
  history.replaceState(null, '', '/settings')
  const host = await show(<SettingsScreen />, SETTINGS)
  expect([...host.querySelectorAll('a.setting-row')].map(row => row.textContent)).toEqual(['Open-MeteoWeatherConnected', 'UnusedWeatherNot connected'])
})

it('says so when an integration does not exist', async () => {
  history.replaceState(null, '', '/settings/integrations/nope')
  expect((await show(<SettingsScreen />, SETTINGS)).textContent).toContain('Integration not found')
})
