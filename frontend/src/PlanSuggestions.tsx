import { useEffect, useState } from 'react'

type Item = { id: string; kind: string; status: string; text: string; note?: string | null }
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

  async function act(id: string, action: 'approve' | 'dismiss') {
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

  if (!view || (!view.pending.length && !(showApproved && view.approved.length))) return null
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
    {showApproved && view.approved.length > 0 && <>
      <b>In use from your notes</b>
      <ul>{view.approved.map(item => <li key={item.id}>
        <p>{item.text}</p>
        <div className="plan-suggestion-actions">
          <button className="secondary-button" disabled={busy === item.id} onClick={() => void act(item.id, 'dismiss')}>Remove</button>
        </div>
      </li>)}</ul>
    </>}
    {error && <p role="alert" className="assistant-error">{error}</p>}
  </section>
}
