import { useEffect, useState, type FormEvent } from 'react'

// Met Office Weather DataHub key: saved encrypted on the server and never shown again.

type Status = { configured: boolean; connected: boolean; message: string; saved_at?: string; temperature_c?: number | null }

export function MetOfficeSettings({ onStatus }: { onStatus?: (status: Status) => void }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const update = (value: Status) => { setStatus(value); onStatus?.(value) }
  useEffect(() => { fetch('/api/v1/integrations/met-office').then(r => r.ok ? r.json() : null).then(value => value && update(value)).catch(() => undefined) }, [])
  const call = async (method: 'PUT' | 'DELETE', body?: unknown) => {
    setBusy(true); setMessage('')
    try {
      const response = await fetch('/api/v1/integrations/met-office', { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      const value = await response.json()
      if (!response.ok) { setMessage(typeof value.detail === 'string' ? value.detail : 'Check the API key and try again.'); return }
      update(value); setApiKey('')
      setMessage(method === 'DELETE' ? 'Key removed.' : `Key saved and checked${typeof value.temperature_c === 'number' ? `: ${value.temperature_c.toFixed(1)}°C at your location now` : ''}.`)
    } catch { setMessage('The server could not be reached. Try again.') } finally { setBusy(false) }
  }
  const save = (event: FormEvent) => { event.preventDefault(); void call('PUT', { api_key: apiKey }) }
  return <div className="met-office-settings">
    <p>The Met Office forecast is used when Open-Meteo is unavailable, for example when its daily limit is reached. It uses the location saved during setup.</p>
    <ol>
      <li>Sign up for free at <a href="https://datahub.metoffice.gov.uk/" target="_blank" rel="noreferrer">Met Office Weather DataHub</a>.</li>
      <li>Subscribe to <b>Site Specific</b> forecasts on the free <b>Global Spot</b> plan (360 calls a day; lifnaEnergy uses about 100).</li>
      <li>Copy the API key from your subscription and paste it below.</li>
    </ol>
    {status?.configured && <p className="connection-ok">Key saved{status.saved_at ? ` on ${new Date(status.saved_at).toLocaleDateString('en-GB')}` : ''}. It is stored encrypted and never shown again.</p>}
    <form className="octopus-form" onSubmit={save}>
      <label>{status?.configured ? 'Replace API key' : 'Met Office API key'}<input type="password" value={apiKey} onChange={event => setApiKey(event.target.value)} autoComplete="new-password" required minLength={20} /></label>
      <button className="primary-button" disabled={busy || apiKey.trim().length < 20}>{busy ? 'Checking…' : 'Save and test key'}</button>
    </form>
    {status?.configured && <button className="secondary-button" disabled={busy} onClick={() => void call('DELETE')}>Remove key</button>}
    {message && <p role="status" aria-live="polite">{message}</p>}
  </div>
}
