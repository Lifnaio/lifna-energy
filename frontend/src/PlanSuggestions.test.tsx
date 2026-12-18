// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { PlanSuggestions } from './PlanSuggestions'

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
const suggestion = { id: 'a1', kind: 'priority_room', status: 'pending', text: 'The plan keeps the bedroom comfortable.', note: 'The bedroom is always cold' }

afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = '' })

it('approves a suggestion only when the household taps Approve', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const fetchMock = vi.fn((url: string, init?: RequestInit) => init?.method === 'POST'
    ? json({ pending: [], approved: [{ ...suggestion, status: 'approved' }] })
    : json({ pending: [suggestion], approved: [] }))
  vi.stubGlobal('fetch', fetchMock)
  const host = document.createElement('div'), root = createRoot(host), changed = vi.fn()
  await act(async () => root.render(<PlanSuggestions showApproved onChanged={changed} />))
  expect(host.textContent).toContain('Nothing changes until you approve')
  expect(host.textContent).toContain('You said: “The bedroom is always cold”')
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
  const approve = [...host.querySelectorAll('button')].find(b => b.textContent === 'Approve')!
  await act(async () => approve.click())
  expect(fetchMock).toHaveBeenCalledWith('/api/v1/plan/adjustments/a1/approve', { method: 'POST' })
  expect(changed).toHaveBeenCalled()
  expect(host.textContent).toContain('In use from your notes')
  expect([...host.querySelectorAll('button')].map(b => b.textContent)).toEqual(['Remove'])
  await act(async () => root.unmount())
})

it('shows nothing when there are no suggestions', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  vi.stubGlobal('fetch', vi.fn(() => json({ pending: [], approved: [{ ...suggestion, status: 'approved' }] })))
  const host = document.createElement('div'), root = createRoot(host)
  await act(async () => root.render(<PlanSuggestions />))
  expect(host.innerHTML).toBe('')
  await act(async () => root.unmount())
})
