import { useEffect, useState, type FormEvent } from 'react'
import { withBase } from './base'
import { call, packCode } from './HomeSync'

// Moves a cloud household to lifnaEnergy in Home Assistant: the cloud app makes a move code,
// the Home Assistant app pulls everything with it and takes over.

export type MoveStatus =
  | { role: 'cloud'; moved_at: string | null }
  | { role: 'home'; state: 'none' | 'running' | 'failed' | 'done'; step?: string; copied?: number; total?: number | null; error?: string; at?: string; readings?: number; unreadable?: string[]; note?: string }

export function moveProgress(status: { step?: string; copied?: number; total?: number | null }) {
  if (status.step === 'switch') return 'Switching over…'
  if (!status.total) return 'Connecting to your cloud account…'
  return `Copying your history: ${Math.min(100, Math.floor(100 * (status.copied ?? 0) / status.total))}%`
}

export function MoveToHome() {
  const [status, setStatus] = useState<MoveStatus | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => { call('/api/v1/home-sync/move', 'GET').then(setStatus).catch(() => undefined) }, [])
  if (status?.role !== 'cloud') return null
  const create = async () => {
    if (busy) return
    setBusy(true); setMessage('')
    try { setCode(packCode('lifnamove1', window.location.origin + withBase('/').replace(/\/$/, ''), (await call('/api/v1/home-sync/move/code', 'POST')).code)) } catch (error) { setMessage((error as Error).message) } finally { setBusy(false) }
  }
  return <section className="card home-sync"><h3>Move to Home Assistant</h3>
    {status.moved_at && <p className="connection-ok" role="status">This home moved to Home Assistant on {new Date(status.moved_at).toLocaleDateString('en-GB', { day: 'numeric', month: 'long' })}. Its integrations and battery control are off here. The data here is kept until you delete this app.</p>}
    {!status.moved_at && <p>Run lifnaEnergy only in Home Assistant, with your history, settings and logins copied across. This cloud app then stops reading your providers and controlling the battery.</p>}
    {code ? <div className="home-sync-code">
      <p>In Home Assistant, open lifnaEnergy, go to <b>Settings</b> and paste this under <b>Move from the cloud</b>. It works once, for two hours.</p>
      <label>Move code<input readOnly value={code} onFocus={event => event.target.select()} /></label>
      <small>Anyone with this code can copy your account, including your provider logins. Don't share it.</small>
      <div className="inline-actions"><button className="secondary-button" onClick={() => { void navigator.clipboard?.writeText(code); setMessage('Move code copied.') }}>Copy code</button><button className="text-button" onClick={() => setCode('')}>Done</button></div>
    </div> : <button className="secondary-button" disabled={busy} onClick={create}>{status.moved_at ? 'Create another move code' : 'Create move code'}</button>}
    {message && <p role="status">{message}</p>}
  </section>
}

export function MoveFromCloud({ onDone = () => window.location.reload() }: { onDone?: () => void }) {
  const [status, setStatus] = useState<MoveStatus | null>(null)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const running = status?.role === 'home' && status.state === 'running'
  useEffect(() => { call('/api/v1/home-sync/move', 'GET').then(setStatus).catch(() => undefined) }, [])
  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => {
      call('/api/v1/home-sync/move', 'GET').then((next: MoveStatus) => { setStatus(next); if (next.role === 'home' && next.state === 'done') onDone() }).catch(() => undefined)
    }, 2000)
    return () => clearInterval(timer)
  }, [running])
  if (status?.role !== 'home') return null
  const start = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    setBusy(true); setError('')
    try { setStatus(await call('/api/v1/home-sync/move/start', 'POST', { code })); setCode('') } catch (failure) { setError((failure as Error).message) } finally { setBusy(false) }
  }
  if (status.state === 'done') return <section className="card home-sync"><h3>Moved from the cloud</h3>
    <p className="connection-ok">lifnaEnergy has run only in Home Assistant since {new Date(status.at!).toLocaleDateString('en-GB', { day: 'numeric', month: 'long' })}. {(status.readings ?? 0).toLocaleString('en-GB')} readings were copied.</p>
    {status.note && <p className="connection-error">{status.note}</p>}
    {!!status.unreadable?.length && <p className="connection-error">These logins couldn't be copied, so enter them again under Integrations: {status.unreadable.join(', ')}.</p>}
    <p>Battery control starts switched off here. To use it, turn on <b>Allow battery control</b> in this app's Configuration tab in Home Assistant, restart it, then turn it on under Comfort.</p>
  </section>
  return <section className="card home-sync"><h3>Move from the cloud</h3>
    <p>Run lifnaEnergy only here. Your history, settings and logins are copied from your cloud account, then this app takes over. Nothing changes until everything has been copied.</p>
    {running ? <p role="status">{moveProgress(status)}</p> : <form className="octopus-form" onSubmit={start}>
      <small>In your cloud lifnaEnergy, open Settings and choose <b>Create move code</b>, then paste it here.</small>
      <label>Move code<input required autoComplete="off" value={code} onChange={event => setCode(event.target.value)} placeholder="lifnamove1." /></label>
      <button className="primary-button" disabled={busy || !code.trim()}>{busy ? 'Starting…' : 'Move everything here'}</button>
    </form>}
    {(error || status.state === 'failed') && <p className="form-error" role="alert">{error || status.error}</p>}
  </section>
}
