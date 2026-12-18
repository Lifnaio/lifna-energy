import { useEffect, useState } from 'react'

type Item = { id: string; kind: string; status: string; text: string; note?: string | null; closed?: boolean }
type View = { pending: Item[]; approved: Item[] }

/** Plan changes the assistant has suggested, waiting for Approve or Dismiss, and the approved ones in use. */
export function PlanSuggestions({ refresh = 0, showApproved = false, onChanged }: { refresh?: number; showApproved?: boolean; onChanged?: () => void }) {
  const [view, setView] = useState<View | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    fetch('/api/v1/plan/adjustments').then(r => r.ok ? r.json() : null).then(body => { if (active && Array.isArray(body?.pending) && Array.isArray(body?.approved)) setView(body) }).catch(() => {})
    return () => { active = false }
  }, [refresh])

  async function act(id: string, action: 'approve' | 'dismiss' | 'close') {
    setBusy(id); setError('')
    try {
      const response = await fetch(`/api/v1/plan/adjustments/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
      const body = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'That didn’t save. Try again.')
      setView(body); onChanged?.()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'That didn’t save. Try again.')
    } finally { setBusy('') }
  }

  if (!view) return null
  const fresh = showApproved ? view.approved.filter(item => !item.closed) : []
  const closed = showApproved ? view.approved.filter(item => item.closed) : []
  const removable = (item: Item) => <li key={item.id}>
    <p>{item.text}</p>
    <div className="plan-suggestion-actions">
      <button className="secondary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'dismiss')}>Remove</button>
    </div>
  </li>
  if (!view.pending.length && !fresh.length) {
    // Approved adjustments the household has closed: still in use, listed quietly here.
    if (!closed.length) return null
    return <details className="plan-adjustments-compact">
      <summary>{closed.length === 1 ? '1 adjustment' : `${closed.length} adjustments`} from your notes in use</summary>
      <ul>{closed.map(removable)}</ul>
      {error && <p role="alert" className="assistant-error">{error}</p>}
    </details>
  }
  return <section className="plan-suggestions" aria-label="Suggested plan changes">
    {view.pending.length > 0 && <>
      <b>Suggested plan changes</b>
      <small>From what you told the assistant. Nothing changes until you approve.</small>
      <ul>{view.pending.map(item => <li key={item.id}>
        <p>{item.text}</p>
        {item.note && <small>You said: “{item.note}”</small>}
        <div className="plan-suggestion-actions">
          <button className="primary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'approve')}>Approve</button>
          <button className="secondary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'dismiss')}>Dismiss</button>
        </div>
      </li>)}</ul>
    </>}
    {fresh.length > 0 && <>
      <b>Approved and in use</b>
      <small>It stays in use after you close this card. You can still review or remove it in the short list on this page.</small>
      <ul>{fresh.map(item => <li key={item.id}>
        <p>{item.text}</p>
        <div className="plan-suggestion-actions">
          <button className="primary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'close')}>Close</button>
          <button className="secondary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'dismiss')}>Remove</button>
        </div>
      </li>)}</ul>
    </>}
    {closed.length > 0 && <small className="plan-suggestions-more">Also in use: {closed.length === 1 ? '1 earlier adjustment' : `${closed.length} earlier adjustments`}.</small>}
    {error && <p role="alert" className="assistant-error">{error}</p>}
  </section>
}
