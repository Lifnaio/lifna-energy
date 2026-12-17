import { useEffect, useState, type FormEvent } from 'react'
import { withBase } from './base'

// Pairs lifnaEnergy in Home Assistant with a cloud lifnaEnergy, so readings
// that only the home network can see (GivEnergy through GivTCP) reach the cloud.

export type HomeSyncStatus =
  | { role: 'cloud'; paired: boolean; created_at?: string; last_seen?: string | null }
  | { role: 'home'; connected: boolean; url?: string; last_ok?: string | null; last_error?: string | null }

async function call(path: string, method: string, body?: unknown) {
  const response = await fetch(path, { method, headers: body === undefined ? undefined : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  let payload: any = null
  try { payload = await response.json() } catch { /* empty body */ }
  if (!response.ok) throw new Error(payload?.detail ?? `Request failed (${response.status}).`)
  return payload
}

// One code carries the cloud address and the key: lifna1.<base64url address>.<key>
export function pairingCode(address: string, token: string) {
  const encoded = btoa(address).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `lifna1.${encoded}.${token}`
}

export function ago(value?: string | null, now = Date.now()) {
  if (!value) return 'not yet'
  const minutes = Math.round((now - new Date(value).getTime()) / 60000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.round(minutes / 60)
  return hours < 48 ? `${hours} h ago` : new Date(value).toLocaleDateString()
}

export function HomeSyncPanel() {
  const [status, setStatus] = useState<HomeSyncStatus | null>(null)
  const [code, setCode] = useState('')
  const [newCode, setNewCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)

  const load = async () => { try { setStatus(await call('/api/v1/home-sync', 'GET')) } catch { setStatus(null) } }
  useEffect(() => { void load() }, [])

  const run = async (work: () => Promise<unknown>, done?: string) => {
    if (busy) return; setBusy(true); setMessage(null)
    try { await work(); if (done) setMessage({ ok: true, text: done }); await load() } catch (error) { setMessage({ ok: false, text: (error as Error).message }) } finally { setBusy(false) }
  }

  if (!status) return null
  const feedback = message && <p className={message.ok ? 'connection-ok' : 'connection-error'} role={message.ok ? 'status' : 'alert'}>{message.text}</p>

  if (status.role === 'cloud') {
    const address = window.location.origin + withBase('/').replace(/\/$/, '')
    return <section className="card home-sync"><h3>Home Assistant</h3>
      <p>GivEnergy is read on your home network, so this cloud app can't fetch it directly. lifnaEnergy in Home Assistant can send its readings here instead, without opening any ports on your router.</p>
      {status.paired && <p className="connection-ok" role="status">Paired. Last readings received {ago(status.last_seen)}.</p>}
      {newCode ? <div className="home-sync-code">
        <p>Open lifnaEnergy in Home Assistant and paste this code where it asks for your cloud pairing code. It is only shown once.</p>
        <label>Pairing code<input readOnly value={pairingCode(address, newCode)} onFocus={event => event.target.select()} /></label>
        <div className="inline-actions"><button className="secondary-button" onClick={() => { void navigator.clipboard?.writeText(pairingCode(address, newCode)); setMessage({ ok: true, text: 'Pairing code copied.' }) }}>Copy code</button><button className="text-button" onClick={() => setNewCode('')}>Done</button></div>
      </div> : <div className="inline-actions">
        <button className="primary-button" disabled={busy} onClick={() => run(async () => setNewCode((await call('/api/v1/home-sync/pairing', 'POST')).code))}>{status.paired ? 'Create a new pairing code' : 'Create pairing code'}</button>
        {status.paired && <button className="text-button" disabled={busy} onClick={() => run(() => call('/api/v1/home-sync/pairing', 'DELETE'), 'Unpaired. Home Assistant can no longer send readings here.')}>Unpair</button>}
      </div>}
      {status.paired && !newCode && <small>A new code replaces the old one, so Home Assistant needs the new code too.</small>}
      {feedback}
    </section>
  }

  const connect = (event: FormEvent) => { event.preventDefault(); void run(async () => { await call('/api/v1/home-sync/upload', 'PUT', { code }); setCode('') }, 'Connected. New readings are sent every minute.') }
  return <section className="card home-sync"><h3>Send readings to the cloud</h3>
    <p>Send GivEnergy readings from here to your cloud lifnaEnergy every minute. Only the readings are sent; your logins stay here.</p>
    {status.connected ? <>
      <p className={status.last_error ? 'connection-error' : 'connection-ok'} role="status">{status.last_error ? `Not sending: ${status.last_error}` : `Sending to ${status.url}. Last sent ${ago(status.last_ok)}.`}</p>
      <button className="text-button" disabled={busy} onClick={() => run(() => call('/api/v1/home-sync/upload', 'DELETE'), 'Stopped sending readings to the cloud.')}>Stop sending</button>
    </> : <form className="octopus-form" onSubmit={connect}>
      <small>In your cloud lifnaEnergy, open Settings and choose <b>Create pairing code</b> under Home Assistant, then paste it here.</small>
      <label>Pairing code<input type="password" required autoComplete="off" value={code} onChange={event => setCode(event.target.value)} /></label>
      <button className="primary-button" disabled={busy}>{busy ? 'Connecting…' : 'Connect'}</button>
    </form>}
    {feedback}
  </section>
}

// First run inside Home Assistant: pair with the cloud account instead of setting everything up again.
export function CloudPairSetup({ onComplete, onLocal }: { onComplete: () => void; onLocal: () => void }) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pair = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return
    setBusy(true); setError('')
    try { await call('/api/v1/home-sync/pair-home', 'POST', { code }); onComplete() } catch (failure) { setError((failure as Error).message); setBusy(false) }
  }
  return <main className="onboarding">
    <div className="auth-brand"><img src="ui/brand/lifnaEnergy-logo.svg?v=lifna-ui" alt="lifnaEnergy" /><p>Connect Home Assistant to your account</p></div>
    <section className="card">
      <h2>Pair with your cloud account</h2>
      <p>Already using lifnaEnergy in the cloud? Pair this copy with it. It then reads your GivEnergy battery and solar from GivTCP here and sends the readings to your cloud account every minute. Octopus, weather and your heat pump stay set up in the cloud app.</p>
      <ol><li>In the cloud app, open <b>Settings</b> and choose <b>Create pairing code</b> under Home Assistant.</li><li>Copy the code and paste it below.</li></ol>
      <form className="octopus-form" onSubmit={pair}>
        <label>Pairing code<input required autoComplete="off" value={code} onChange={event => setCode(event.target.value)} placeholder="lifna1." /></label>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="primary-button" disabled={busy || !code.trim()}>{busy ? 'Pairing…' : 'Pair and finish'}</button>
      </form>
    </section>
    <button className="text-button" onClick={onLocal}>Set up this copy on its own instead</button>
  </main>
}
