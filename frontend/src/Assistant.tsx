import { useEffect, useRef, useState, type FormEvent } from 'react'
import './assistant.css'
import { AssistantText } from './AssistantText'
import { PlanSuggestions } from './PlanSuggestions'
import { Icon } from './ui'

type Turn = { role: 'user' | 'assistant'; content: string }
type Briefing = { available: boolean; date?: string; summary?: string; suggestions?: { title: string; detail: string; area: string; estimated_benefit: string }[] }

const SUGGESTIONS = [
  'What have you learned about how we heat our home?',
  'How much have I spent today, and why?',
  'Is my heat pump running efficiently?',
  'What will the plan do tonight, and is it worth it?',
  'When should our hot water heat up?',
]
const STORAGE_KEY = 'lifna-assistant-turns'

function savedTurns(): Turn[] {
  try {
    const value = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? '[]')
    return Array.isArray(value) ? value.filter(t => (t?.role === 'user' || t?.role === 'assistant') && typeof t.content === 'string') : []
  } catch { return [] }
}

/** Ask-the-assistant button and chat panel. Shows nothing unless the server has the assistant turned on. */
function failureMessage(status: number, body: { detail?: unknown }): string {
  if (typeof body.detail === 'string') return body.detail
  if (status === 202 || status === 408 || status === 504 || status === 524) return 'That answer is taking too long. Please try again.'
  if (status === 401) return 'Please sign in again to use the assistant.'
  if (status === 422) return 'That message could not be sent. Try a shorter question.'
  return 'The assistant could not answer just now. Please try again.'
}

export function Assistant() {
  const [available, setAvailable] = useState(false)
  const [open, setOpen] = useState(false)
  const [turns, setTurns] = useState<Turn[]>(savedTurns)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [briefing, setBriefing] = useState<Briefing | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    let active = true
    fetch('/api/v1/assistant').then(r => r.ok ? r.json() : null).then(body => { if (active) setAvailable(Boolean(body?.available)) }).catch(() => {})
    return () => { active = false }
  }, [])
  useEffect(() => { try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(turns.slice(-40))) } catch { /* private mode */ } }, [turns])
  useEffect(() => { end.current?.scrollIntoView?.({ block: 'end' }) }, [turns, busy, open])
  useEffect(() => { if (open) input.current?.focus() }, [open])
  useEffect(() => {
    if (!open || briefing) return
    fetch('/api/v1/assistant/insights').then(r => r.ok ? r.json() : null).then(body => { if (body) setBriefing(body) }).catch(() => {})
  }, [open, briefing])

  if (!available) return null

  async function ask(question: string) {
    const text = question.trim()
    if (!text || busy) return
    const next: Turn[] = [...turns, { role: 'user', content: text }]
    setTurns(next); setDraft(''); setBusy(true); setError('')
    try {
      let response = await fetch('/api/v1/assistant/chat', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: next.slice(-20) }),
      })
      let body = await response.json().catch(() => ({}))
      // A long answer carries on in the background; ask for it until it is ready.
      for (let tries = 0; response.status === 202 && typeof body.job === 'string' && tries < 30; tries++) {
        response = await fetch(`/api/v1/assistant/chat/${encodeURIComponent(body.job)}`)
        body = await response.json().catch(() => ({}))
      }
      if (!response.ok || response.status === 202) throw new Error(failureMessage(response.status, body))
      setTurns([...next, { role: 'assistant', content: String(body.reply || "I couldn't find an answer to that.") }])
    } catch (failure) {
      setTurns(turns)
      setDraft(text)
      setError(failure instanceof Error ? failure.message : 'The assistant could not answer just now.')
    } finally { setBusy(false) }
  }
  const submit = (event: FormEvent) => { event.preventDefault(); void ask(draft) }

  return <>
    {!open && <button className="assistant-launcher" onClick={() => setOpen(true)} aria-label="Ask the energy assistant"><Icon name="sparkles" /> Ask</button>}
    {open && <section className="assistant-panel" role="dialog" aria-label="Energy assistant">
      <header>
        <div><b>Energy assistant</b><small>Learns how your home is used and suggests savings. It can't change any settings.</small></div>
        <div className="assistant-actions">
          {turns.length > 0 && <button className="text-button" onClick={() => { setTurns([]); setError('') }}>New chat</button>}
          <button className="assistant-close" onClick={() => setOpen(false)} aria-label="Close the assistant">×</button>
        </div>
      </header>
      <div className="assistant-log" aria-live="polite">
        <PlanSuggestions refresh={turns.length} />
        {turns.length === 0 && <div className="assistant-intro">
          <p>Ask about your costs, comfort, heating, hot water, cooling or the plan. It learns from your thermostats, cylinder, heat pump and the forecast, and remembers what you tell it about your routine. Suggestions follow Heat Geek principles: low flow temperatures, weather compensation and steady running.</p>
          {briefing?.available && <div className="assistant-briefing">
            <b>This morning’s briefing</b>
            <AssistantText text={briefing.summary ?? ''} />
            {(briefing.suggestions ?? []).map(item => <details key={item.title}><summary>{item.title}<small>{item.estimated_benefit}</small></summary><AssistantText text={item.detail} /></details>)}
          </div>}
          <div className="assistant-suggestions">{SUGGESTIONS.map(s => <button key={s} onClick={() => void ask(s)}>{s}</button>)}</div>
          <small>Your question and the readings it needs are sent to Anthropic's Claude to answer.</small>
        </div>}
        {turns.map((turn, index) => turn.role === 'assistant'
          ? <div key={index} className="assistant-turn assistant"><AssistantText text={turn.content} /></div>
          : <p key={index} className="assistant-turn user">{turn.content}</p>)}
        {busy && <p className="assistant-turn assistant pending" role="status">Looking at your readings…</p>}
        {error && <p className="assistant-error" role="alert">{error}</p>}
        <div ref={end} />
      </div>
      <form onSubmit={submit}>
        <textarea ref={input} value={draft} maxLength={2000} rows={2} placeholder="Ask a question" aria-label="Your question"
          onChange={e => setDraft(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void ask(draft) } }} />
        <button className="primary-button" disabled={busy || !draft.trim()}>Send</button>
      </form>
    </section>}
  </>
}
