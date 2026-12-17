// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { PluginSettings, formatReading, pluginState, type LoadedPlugin } from './Plugins'

const base: LoadedPlugin = {
  id: 'org.lifnaenergy.vaillant', name: 'Vaillant', enabled: false, secret_fields: ['username', 'password'], credentials_saved: {},
  configuration_schema: { properties: { brand: { type: 'string', title: 'Brand', enum: ['vaillant', 'sdbg'], enumNames: ['Vaillant', 'Saunier Duval'], default: 'vaillant' }, country: { type: 'string', title: 'Country', default: 'unitedkingdom' } }, secret_titles: { username: 'myVAILLANT email', password: 'myVAILLANT password' } },
  config: {}, status: {}, job_state: [],
}
afterEach(() => { vi.unstubAllGlobals(); document.body.replaceChildren() })

function setValue(input: HTMLInputElement, value: string) {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

async function render(server: { plugin: LoadedPlugin | null }) {
  const calls: { path: string; method: string; body: any }[] = []
  const fetch = vi.fn().mockImplementation(async (path: string, options: any = {}) => {
    const method = options.method ?? 'GET'; const body = options.body ? JSON.parse(options.body) : undefined
    calls.push({ path, method, body })
    if (path === '/api/v1/plugins') return { ok: true, status: 200, json: async () => ({ plugins: server.plugin ? [server.plugin] : [], unavailable: [] }) }
    if (path.endsWith('/credentials')) { server.plugin = { ...server.plugin!, credentials_saved: { username: 't', password: 't' } }; return { ok: true, status: 200, json: async () => ({}) } }
    if (path.endsWith('/readings')) return { ok: true, status: 200, json: async () => ({ readings: [{ device_id: 's:zone:0', metric: 'room_temp_c', value: 20.46, observed_at: '2026-12-17T15:00:00+00:00', quality: 'measured' }], device_names: { 's:zone:0': 'Living room' } }) }
    if (method === 'PUT') { server.plugin = { ...server.plugin!, enabled: body.enabled ?? server.plugin!.enabled, config: body.config ?? server.plugin!.config, job_state: [{ job: 'live', next_run: 0, running: false, failures: 0, last_success: null, last_error: null }] }; return { ok: true, status: 200, json: async () => server.plugin } }
    return { ok: true, status: 200, json: async () => ({}) }
  })
  vi.stubGlobal('fetch', fetch); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'); document.body.append(host); const root = createRoot(host)
  await act(async () => root.render(<PluginSettings pluginId="org.lifnaenergy.vaillant" />))
  return { host, calls, root }
}

it('saves the login first, then enables with the chosen settings, and never shows secrets', async () => {
  const server = { plugin: { ...base } as LoadedPlugin | null }
  const { host, calls, root } = await render(server)
  const submit = host.querySelector('button.primary-button') as HTMLButtonElement
  expect(submit.disabled).toBe(true)
  await act(async () => { setValue(host.querySelector('input[name=username]')!, 'owner@example.com'); setValue(host.querySelector('input[name=password]')!, 'secret-pass') })
  expect((host.querySelector('select[name=brand]') as HTMLSelectElement).value).toBe('vaillant')
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
  const writes = calls.filter(call => call.method !== 'GET')
  expect(writes[0]).toEqual({ path: '/api/v1/plugins/org.lifnaenergy.vaillant/credentials', method: 'PUT', body: { values: { username: 'owner@example.com', password: 'secret-pass' } } })
  expect(writes[1].body).toEqual({ enabled: true, config: { brand: 'vaillant', country: 'unitedkingdom' } })
  expect((host.querySelector('input[name=password]') as HTMLInputElement).value).toBe('')
  expect(host.textContent).not.toContain('secret-pass')
  expect(host.textContent).toContain('Connecting')
  expect(host.textContent).toContain('20.5°C')
  expect(host.textContent).toContain('Living room · Room temperature')
  await act(async () => root.unmount())
})

it('keeps saved credentials when fields are left blank', async () => {
  const server = { plugin: { ...base, enabled: true, credentials_saved: { username: 't', password: 't' }, job_state: [{ job: 'live', next_run: 0, running: false, failures: 0, last_success: 1, last_error: null }] } as LoadedPlugin | null }
  const { host, calls, root } = await render(server)
  expect((host.querySelector('button.primary-button') as HTMLButtonElement).disabled).toBe(false)
  await act(async () => host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
  expect(calls.some(call => call.path.endsWith('/credentials'))).toBe(false)
  await act(async () => root.unmount())
})

it('explains when the plugin is not turned on for the server', async () => {
  const { host, root } = await render({ plugin: null })
  expect(host.textContent).toContain('ENABLED_PLUGINS')
  await act(async () => root.unmount())
})

it('summarises state and formats readings', () => {
  expect(pluginState(undefined).label).toBe('Not available')
  expect(pluginState({ ...base, enabled: true, job_state: [{ job: 'live', next_run: 0, running: false, failures: 2, last_success: 1, last_error: 'quota' }] }).label).toBe('Needs attention')
  expect(formatReading({ device_id: 'd', metric: 'heat_pump_electric_power_w', value: 850.4, observed_at: '', quality: '' })).toBe('850 W')
  expect(formatReading({ device_id: 'd', metric: 'heat_pump_electric_kwh', value: 0.9, observed_at: '', quality: '' })).toBe('0.90 kWh')
  expect(formatReading({ device_id: 'd', metric: 'x-meross-heating', value: 1, observed_at: '', quality: '' })).toBe('Yes')
  expect(formatReading({ device_id: 'd', metric: 'x-meross-online', value: 0, observed_at: '', quality: '' })).toBe('No')
  expect(formatReading({ device_id: 'd', metric: 'x-meross-mode', value: 'schedule', observed_at: '', quality: '' })).toBe('Schedule')
})
