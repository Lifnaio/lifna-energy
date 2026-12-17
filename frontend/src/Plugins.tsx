import { useEffect, useRef, useState, type FormEvent } from 'react'
import { RouteLink } from './routing'

// Settings for plugins loaded on this server (see /api/v1/plugins). Credentials
// are write-only: the server reports which fields are saved, never their values.

type Job = { job: string; next_run: number; running: boolean; failures: number; last_success: number | null; last_error: string | null }
type Field = { type?: string; title?: string; description?: string; default?: unknown; enum?: string[]; enumNames?: string[] }
export type LoadedPlugin = {
  id: string; name: string; enabled: boolean; secret_fields: string[]; credentials_saved: Record<string, string>
  configuration_schema: { properties?: Record<string, Field>; secret_titles?: Record<string, string> }
  config: Record<string, unknown>; status: { state?: string; message?: string | null; at?: number }
  job_state: Job[]; documentation?: string | null; license?: string | null
  execution_location?: string; home_sync?: { last_seen?: string | null } | null
}
type Reading = { device_id: string; device_name?: string | null; metric: string; value: number | string; observed_at: string; quality: string }

const UNITS: Record<string, string> = { _c: '°C', _w: 'W', _kwh: 'kWh', _pct: '%', _bar: 'bar' }
const METRIC_NAMES: Record<string, string> = {
  room_temp_c: 'Room temperature', room_setpoint_c: 'Room target', flow_temp_c: 'Flow temperature',
  outdoor_temp_c: 'Outdoor temperature', dhw_temp_c: 'Hot water temperature', dhw_setpoint_c: 'Hot water target',
  heat_pump_electric_power_w: 'Heat pump power', heat_pump_electric_kwh: 'Heat pump electricity',
  heat_pump_heat_kwh: 'Heat generated', 'x-vaillant-water_pressure_bar': 'Water pressure',
  'x-vaillant-environment_kwh': 'Heat taken from outside air',
  'x-meross-mode': 'Mode', 'x-meross-heating': 'Heating now', 'x-meross-window_open': 'Window open',
  'x-meross-online': 'Online', plug_on: 'Switched on',
  solar_power_w: 'Solar power', home_power_w: 'Home use', battery_soc_pct: 'Battery charge',
  grid_power_w: 'Grid power (+ import, − export)', battery_power_w: 'Battery power (+ discharging, − charging)',
  'x-givenergy-solar_today_kwh': 'Solar today', 'x-givenergy-import_today_kwh': 'Imported today',
  'x-givenergy-export_today_kwh': 'Exported today', 'x-givenergy-home_today_kwh': 'Home use today',
  'x-givenergy-battery_charge_today_kwh': 'Battery charged today', 'x-givenergy-battery_discharge_today_kwh': 'Battery discharged today',
}
// Metrics stored as 1/0 (or True/False text) that read better as Yes/No.
const YES_NO = new Set(['plug_on', 'x-meross-heating', 'x-meross-window_open', 'x-meross-online'])
const titleCase = (value: string) => value.replace(/^x-[a-z0-9]+-/, '').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase())
export function metricLabel(metric: string) { return METRIC_NAMES[metric] ?? titleCase(metric) }
export function formatReading(reading: Reading) {
  if (YES_NO.has(reading.metric)) return [1, '1', 'true', 'True'].includes(reading.value as never) ? 'Yes' : 'No'
  if (typeof reading.value !== 'number') return String(reading.value).replace(/^./, c => c.toUpperCase())
  const unit = Object.entries(UNITS).find(([suffix]) => reading.metric.endsWith(suffix))?.[1] ?? ''
  const digits = unit === 'W' ? 0 : unit === 'kWh' ? 2 : 1
  return `${reading.value.toFixed(digits)}${unit && unit !== '%' && unit !== '°C' ? ' ' : ''}${unit}`
}
const when = (seconds: number | null | undefined) => seconds ? new Date(seconds * 1000).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' }) : 'never'

const time = (value: string) => new Date(value).toLocaleString('en-GB', { dateStyle: 'short', timeStyle: 'short' })
// Energy readings are totals for the hour that ends at observed_at.
export function readingTime(reading: Reading) {
  if (!reading.metric.endsWith('_kwh')) return time(reading.observed_at)
  const end = new Date(reading.observed_at); const start = new Date(end.getTime() - 3600_000)
  const hhmm = (date: Date) => date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return `${end.toLocaleDateString('en-GB', { day: '2-digit', month: '2-digit', year: 'numeric' })}, ${hhmm(start)}–${hhmm(end)}`
}
// One group per device, named by the plugin. Groups with live values come before hourly energy totals.
export function groupReadings(readings: Reading[]) {
  const groups = new Map<string, { key: string; name: string; readings: Reading[]; energy: boolean }>()
  for (const reading of readings) {
    const group = groups.get(reading.device_id) ?? { key: reading.device_id, name: reading.device_name || reading.device_id, readings: [], energy: true }
    group.readings.push(reading); group.energy = group.energy && reading.metric.endsWith('_kwh')
    groups.set(reading.device_id, group)
  }
  return [...groups.values()].sort((a, b) => Number(a.energy) - Number(b.energy))
}

export function pluginState(plugin: LoadedPlugin | undefined, now = Date.now()): { connected: boolean; label: string; message: string } {
  if (!plugin) return { connected: false, label: 'Not available', message: 'This plugin is not turned on for this server.' }
  const copied = plugin.home_sync?.last_seen
  if (!plugin.enabled && copied) {
    const minutes = (now - new Date(copied).getTime()) / 60000
    const time = new Date(copied).toLocaleString([], { hour: '2-digit', minute: '2-digit', day: 'numeric', month: 'short' })
    return minutes > 15
      ? { connected: false, label: 'Needs attention', message: `No readings from Home Assistant since ${time}. Check that lifnaEnergy is running in Home Assistant.` }
      : { connected: true, label: 'Connected through Home Assistant', message: `Readings are copied from lifnaEnergy in Home Assistant. Last copy ${time}.` }
  }
  if (!plugin.enabled) return { connected: false, label: 'Not connected', message: plugin.secret_fields?.length ? 'Enter your login details to connect.' : 'Choose your settings below, then select Save and connect.' }
  const failing = plugin.job_state.find(job => job.failures > 0)
  if (failing) return { connected: false, label: 'Needs attention', message: failing.last_error || 'The last update failed; it will retry automatically.' }
  if (!plugin.job_state.some(job => job.last_success)) return { connected: false, label: 'Connecting', message: 'Waiting for the first readings. This usually takes under a minute.' }
  return { connected: true, label: 'Connected', message: plugin.status.message ? `Last update: ${plugin.status.message}.` : 'Receiving readings.' }
}

async function send(path: string, method: string, body?: unknown) {
  const response = await fetch(path, { method, headers: body === undefined ? undefined : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  let payload: any = null
  try { payload = await response.json() } catch { /* empty body */ }
  if (response.status === 401) window.dispatchEvent(new Event('session-expired'))
  if (!response.ok) throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'The server did not accept that. Please try again.')
  return payload
}

export function PluginSettings({ pluginId }: { pluginId: string }) {
  const [plugin, setPlugin] = useState<LoadedPlugin | null | undefined>(undefined)
  const [installed, setInstalled] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cloudInstall, setCloudInstall] = useState(false)
  useEffect(() => { fetch('/api/v1/home-sync').then(response => response.ok ? response.json() : null).then(status => setCloudInstall(status?.role === 'cloud')).catch(() => undefined) }, [])
  const [secrets, setSecrets] = useState<Record<string, string>>({})
  const [config, setConfig] = useState<Record<string, unknown>>({})
  const [readings, setReadings] = useState<Reading[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const polls = useRef(0)
  const base = `/api/v1/plugins/${encodeURIComponent(pluginId)}`

  const load = async () => {
    try {
      const result = await send('/api/v1/plugins', 'GET')
      const found: LoadedPlugin | undefined = result.plugins.find((item: LoadedPlugin) => item.id === pluginId)
      setInstalled((result.installed_not_enabled ?? []).includes(pluginId))
      // A plugin that is listed but missing from this server's code is treated like one never released.
      setLoadError((result.unavailable ?? []).find((item: { entry_point: string; missing?: boolean }) => item.entry_point === pluginId && !item.missing)?.reason ?? null)
      setPlugin(found ?? null)
      if (found) {
        setConfig(current => Object.keys(current).length ? current : defaults(found))
        if (found.enabled || found.home_sync) setReadings((await send(`${base}/readings`, 'GET')).readings)
      }
      return found
    } catch (error) {
      setMessage({ ok: false, text: (error as Error).message })
      return undefined
    }
  }
  useEffect(() => { void load() }, [pluginId])

  // After connecting, check every 10 seconds for up to two minutes until readings arrive.
  useEffect(() => {
    if (!plugin?.enabled || pluginState(plugin).label !== 'Connecting' || polls.current >= 12) return
    const timer = window.setTimeout(() => { polls.current += 1; void load() }, 10000)
    return () => window.clearTimeout(timer)
  }, [plugin])

  if (plugin === undefined) return <p role="status">Checking this plugin…</p>
  if (plugin === null) return <div className="plugin-settings">{loadError
    ? <p>This plugin is listed in <code>ENABLED_PLUGINS</code> but could not be loaded on this server: {loadError}. Check the deploy logs, fix it and redeploy.</p>
    : installed
    ? <p>This plugin is installed but not turned on for this server. The person who runs this lifnaEnergy installation adds <code>{pluginId}</code> to the <code>ENABLED_PLUGINS</code> setting (comma-separated) and redeploys; then you can connect it here.</p>
    : <p>The version of lifnaEnergy running on this server does not include this integration yet, so there is nothing to turn on. If it was released recently, redeploy the server to pick it up.</p>}</div>

  const properties = plugin.configuration_schema.properties ?? {}
  const titles = plugin.configuration_schema.secret_titles ?? {}
  const missing = plugin.secret_fields.filter(field => !plugin.credentials_saved[field] && !secrets[field]?.trim())
  const state = pluginState(plugin)
  const copied = !plugin.enabled && Boolean(plugin.home_sync?.last_seen)

  const connect = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return
    setBusy(true); setMessage(null)
    try {
      const values = Object.fromEntries(Object.entries(secrets).map(([key, value]) => [key, value.trim()]).filter(([, value]) => value))
      if (Object.keys(values).length) await send(`${base}/credentials`, 'PUT', { values })
      await send(base, 'PUT', { enabled: true, config })
      setSecrets({}); polls.current = 0
      setMessage({ ok: true, text: 'Saved. Fetching the first readings now; this page updates by itself.' })
      await load()
    } catch (error) { setMessage({ ok: false, text: (error as Error).message }) } finally { setBusy(false) }
  }
  const action = async (run: () => Promise<unknown>, done: string) => {
    if (busy) return; setBusy(true); setMessage(null)
    try { await run(); setMessage({ ok: true, text: done }); await load() } catch (error) { setMessage({ ok: false, text: (error as Error).message }) } finally { setBusy(false) }
  }

  return <div className="plugin-settings">
    <p className={state.connected ? 'connection-ok' : 'connection-error'} role="status">{state.label}: {state.message}</p>
    {copied ? <>
      <h4>Latest readings</h4>
      {readings.length ? <ReadingsTable readings={readings} /> : <p>No readings yet.</p>}
      <small>To stop, choose Unpair under Home Assistant in Settings.</small>
    </> : <>
    {pluginId === 'org.lifnaenergy.givenergy' && cloudInstall && !plugin.enabled && <div className="connection-methods">
      <h4>How to connect GivEnergy</h4>
      <div className="plugin-option selected"><b>GivTCP via Home Assistant (recommended)</b><small>Run lifnaEnergy in Home Assistant next to GivTCP and pair it with this account. Readings arrive every minute, with no GivEnergy call limits and no router ports opened.</small><RouteLink className="secondary-button" href="/settings/integrations/org-lifnaenergy-home-assistant">Pair with Home Assistant →</RouteLink></div>
      <div className="plugin-option"><b>GivEnergy cloud API</b><small>Uses an API key from your GivEnergy account and counts against GivEnergy's API call allowance. Not available yet.</small></div>
    </div>}
    {plugin.execution_location === 'local_agent' && !plugin.enabled && !(pluginId === 'org.lifnaenergy.givenergy' && cloudInstall) && <p>This integration reads your home network. If this lifnaEnergy runs in the cloud, run lifnaEnergy in Home Assistant too and pair them under <b>Settings → Home Assistant</b>; the readings then appear here.</p>}
    <details className="direct-connection" open={!(pluginId === 'org.lifnaenergy.givenergy' && cloudInstall) || plugin.enabled}><summary>{pluginId === 'org.lifnaenergy.givenergy' && cloudInstall ? 'Advanced: read GivTCP directly (only when this lifnaEnergy runs on your home network)' : 'Connection settings'}</summary>
    <form className="octopus-form" onSubmit={connect}>
      {plugin.secret_fields.map(field => {
        const secret = /password|key|token|secret/.test(field)
        return <label key={field}>{titles[field] ?? titleCase(field)}
          <input name={field} type={secret ? 'password' : field.includes('user') || field.includes('email') ? 'email' : 'text'}
            autoComplete={secret ? 'new-password' : 'off'} value={secrets[field] ?? ''}
            placeholder={plugin.credentials_saved[field] ? 'Saved. Leave blank to keep it.' : ''}
            onChange={event => setSecrets(values => ({ ...values, [field]: event.target.value }))} />
        </label>
      })}
      {Object.entries(properties).map(([key, field]) => <label key={key}>{field.title ?? titleCase(key)}
        {field.enum
          ? <select name={key} value={String(config[key] ?? '')} onChange={event => setConfig(values => ({ ...values, [key]: event.target.value }))}>{field.enum.map((option, index) => <option key={option} value={option}>{field.enumNames?.[index] ?? option}</option>)}</select>
          : <input name={key} type={field.type === 'integer' || field.type === 'number' ? 'number' : 'text'} value={String(config[key] ?? '')}
              onChange={event => setConfig(values => ({ ...values, [key]: field.type === 'integer' ? parseInt(event.target.value, 10) : field.type === 'number' ? parseFloat(event.target.value) : event.target.value }))} />}
        {field.description && <small>{field.description}</small>}
      </label>)}
      <small>{plugin.secret_fields.length > 0 && 'Login details are encrypted on this server and never shown again. '}Connecting only reads data; it never changes your equipment.</small>
      <button className="primary-button" disabled={busy || missing.length > 0}>{busy ? 'Saving…' : plugin.enabled ? 'Save changes' : 'Save and connect'}</button>
    </form>
    </details>
    {message && <p className={message.ok ? 'connection-ok' : 'connection-error'} role={message.ok ? 'status' : 'alert'}>{message.text}</p>}
    {plugin.enabled && <>
      <div className="inline-actions">
        <button className="secondary-button" disabled={busy} onClick={() => action(() => send(`${base}/refresh`, 'POST'), 'Update requested. Minimum intervals still apply, so it may take a few minutes.')}>Update now</button>
        <button className="secondary-button" disabled={busy} onClick={() => action(() => send(base, 'PUT', { enabled: false }), 'Paused. Your login is kept; nothing is fetched until you connect again.')}>Pause</button>
      </div>
      <h4>Latest readings</h4>
      {readings.length ? <ReadingsTable readings={readings} /> : <p>No readings yet.</p>}
      <details><summary>Update schedule</summary>{plugin.job_state.map(job => <p key={job.job}><b>{titleCase(job.job)}</b>: last success {when(job.last_success)}; next {job.running ? 'running now' : when(job.next_run)}{job.last_error ? `; last problem: ${job.last_error}` : ''}</p>)}</details>
    </>}
    {(plugin.enabled || Object.keys(plugin.credentials_saved).length > 0) && <div className="inline-actions">
      {confirmRemove
        ? <><span>Remove the login and all readings from this plugin?</span><button className="secondary-button" disabled={busy} onClick={() => action(async () => { await send(base, 'DELETE'); setConfirmRemove(false); setConfig({}) }, 'Disconnected. The login and readings were removed.')}>Yes, remove</button><button className="text-button" onClick={() => setConfirmRemove(false)}>Cancel</button></>
        : <button className="text-button" onClick={() => setConfirmRemove(true)}>Disconnect and remove data</button>}
    </div>}
    </>}
  </div>
}

function ReadingsTable({ readings }: { readings: Reading[] }) {
  return <table className="plugin-readings">{groupReadings(readings).map(group => <tbody key={group.key}>
    <tr><th colSpan={3} scope="rowgroup" className="reading-group">{group.name}</th></tr>
    {group.readings.map(reading => <tr key={reading.device_id + reading.metric}><th scope="row">{metricLabel(reading.metric)}</th><td>{formatReading(reading)}</td><td><small>{readingTime(reading)}</small></td></tr>)}
  </tbody>)}</table>
}

function defaults(plugin: LoadedPlugin) {
  const values: Record<string, unknown> = {}
  for (const [key, field] of Object.entries(plugin.configuration_schema.properties ?? {})) {
    const value = plugin.config[key] ?? field.default ?? field.enum?.[0]
    if (value !== undefined) values[key] = value
  }
  return values
}
