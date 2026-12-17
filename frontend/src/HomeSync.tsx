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
  const [url, setUrl] = useState('')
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
        <p>In lifnaEnergy in Home Assistant, go to <b>Settings</b>, find <b>Send readings to the cloud</b>, and paste these two values. The code is only shown once.</p>
        <label>Cloud address<input readOnly value={address} onFocus={event => event.target.select()} /></label>
        <label>Pairing code<input readOnly value={newCode} onFocus={event => event.target.select()} /></label>
        <div className="inline-actions"><button className="secondary-button" onClick={() => { void navigator.clipboard?.writeText(newCode); setMessage({ ok: true, text: 'Pairing code copied.' }) }}>Copy code</button><button className="text-button" onClick={() => setNewCode('')}>Done</button></div>
      </div> : <div className="inline-actions">
        <button className="primary-button" disabled={busy} onClick={() => run(async () => setNewCode((await call('/api/v1/home-sync/pairing', 'POST')).code))}>{status.paired ? 'Create a new pairing code' : 'Create pairing code'}</button>
        {status.paired && <button className="text-button" disabled={busy} onClick={() => run(() => call('/api/v1/home-sync/pairing', 'DELETE'), 'Unpaired. Home Assistant can no longer send readings here.')}>Unpair</button>}
      </div>}
      {status.paired && !newCode && <small>A new code replaces the old one, so Home Assistant needs the new code too.</small>}
      {feedback}
    </section>
  }

  const connect = (event: FormEvent) => { event.preventDefault(); void run(async () => { await call('/api/v1/home-sync/upload', 'PUT', { url, code }); setCode('') }, 'Connected. New readings are sent every minute.') }
  return <section className="card home-sync"><h3>Send readings to the cloud</h3>
    <p>Send GivEnergy readings from here to your cloud lifnaEnergy every minute. Only the readings are sent; your logins stay here.</p>
    {status.connected ? <>
      <p className={status.last_error ? 'connection-error' : 'connection-ok'} role="status">{status.last_error ? `Not sending: ${status.last_error}` : `Sending to ${status.url}. Last sent ${ago(status.last_ok)}.`}</p>
      <button className="text-button" disabled={busy} onClick={() => run(() => call('/api/v1/home-sync/upload', 'DELETE'), 'Stopped sending readings to the cloud.')}>Stop sending</button>
    </> : <form className="octopus-form" onSubmit={connect}>
      <small>In your cloud lifnaEnergy, open Settings and choose <b>Create pairing code</b> under Home Assistant.</small>
      <label>Cloud address<input type="url" required placeholder="https://" value={url} onChange={event => setUrl(event.target.value)} /></label>
      <label>Pairing code<input type="password" required autoComplete="off" value={code} onChange={event => setCode(event.target.value)} /></label>
      <button className="primary-button" disabled={busy}>{busy ? 'Connecting…' : 'Connect'}</button>
    </form>}
    {feedback}
  </section>
}
