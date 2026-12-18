// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { Assistant } from './Assistant'

function json(body: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }))
}

async function mount() {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'); document.body.append(host)
  const root = createRoot(host)
  await act(async () => root.render(<Assistant />))
  return { host, root }
}

afterEach(() => { vi.unstubAllGlobals(); sessionStorage.clear(); document.body.innerHTML = '' })

it('stays hidden when the server has the assistant turned off', async () => {
  vi.stubGlobal('fetch', vi.fn(() => json({ available: false })))
  const { host, root } = await mount()
  expect(host.innerHTML).toBe('')
  await act(async () => root.unmount())
})

it('asks a suggested question and shows the reply', async () => {
  const fetchMock = vi.fn((url: string, init?: RequestInit) => url === '/api/v1/assistant'
    ? json({ available: true })
    : url === '/api/v1/assistant/insights'
      ? json({ available: true, summary: 'A mild day ahead.', suggestions: [{ title: 'Lower the heating curve', detail: 'Rooms held target.', area: 'heating', estimated_benefit: 'about £3 a month' }] })
      : json({ reply: 'You have spent £3.21 today.', tools_used: ['get_costs'] }))
  vi.stubGlobal('fetch', fetchMock)
  const { host, root } = await mount()
  await act(async () => (host.querySelector('.assistant-launcher') as HTMLButtonElement).click())
  expect(host.textContent).toContain("can't change any settings")
  expect(host.querySelector('.assistant-briefing')?.textContent).toContain('Lower the heating curve')
  await act(async () => (host.querySelector('.assistant-suggestions button') as HTMLButtonElement).click())
  const call = fetchMock.mock.calls.find(([url]) => url === '/api/v1/assistant/chat')!
  expect(JSON.parse(String(call[1]!.body))).toEqual({ messages: [{ role: 'user', content: 'What have you learned about how we heat our home?' }] })
  expect(host.querySelector('.assistant-turn.assistant')?.textContent).toBe('You have spent £3.21 today.')
  await act(async () => root.unmount())
})

it('keeps the question and shows the error when the answer fails', async () => {
  vi.stubGlobal('fetch', vi.fn((url: string) => url === '/api/v1/assistant'
    ? json({ available: true })
    : url === '/api/v1/assistant/insights' ? json({ available: false })
    : json({ detail: 'You\u2019ve asked a lot of questions this hour.' }, 429)))
  const { host, root } = await mount()
  await act(async () => (host.querySelector('.assistant-launcher') as HTMLButtonElement).click())
  await act(async () => (host.querySelector('.assistant-suggestions button') as HTMLButtonElement).click())
  expect(host.querySelector('[role=alert]')?.textContent).toContain('a lot of questions')
  expect((host.querySelector('textarea') as HTMLTextAreaElement).value).toBe('What have you learned about how we heat our home?')
  expect(host.querySelectorAll('.assistant-turn').length).toBe(0)
  await act(async () => root.unmount())
})

it('waits for a slow answer by asking again', async () => {
  const fetchMock = vi.fn((url: string) => url === '/api/v1/assistant'
    ? json({ available: true })
    : url === '/api/v1/assistant/insights' ? json({ available: false })
    : url === '/api/v1/assistant/chat' ? json({ status: 'running', job: 'abc' }, 202)
    : fetchMock.mock.calls.filter(([u]) => u === '/api/v1/assistant/chat/abc').length < 2
      ? json({ status: 'running', job: 'abc' }, 202)
      : json({ reply: 'Night export earns about 11p a night.', tools_used: ['get_night_export_check'] }))
  vi.stubGlobal('fetch', fetchMock)
  const { host, root } = await mount()
  await act(async () => (host.querySelector('.assistant-launcher') as HTMLButtonElement).click())
  await act(async () => (host.querySelector('.assistant-suggestions button') as HTMLButtonElement).click())
  expect(host.querySelector('.assistant-turn.assistant')?.textContent).toBe('Night export earns about 11p a night.')
  await act(async () => root.unmount())
})

it('explains a gateway timeout instead of a blank error', async () => {
  vi.stubGlobal('fetch', vi.fn((url: string) => url === '/api/v1/assistant'
    ? json({ available: true })
    : url === '/api/v1/assistant/insights' ? json({ available: false })
    : Promise.resolve(new Response('<html>Gateway Timeout</html>', { status: 504 }))))
  const { host, root } = await mount()
  await act(async () => (host.querySelector('.assistant-launcher') as HTMLButtonElement).click())
  await act(async () => (host.querySelector('.assistant-suggestions button') as HTMLButtonElement).click())
  expect(host.querySelector('[role=alert]')?.textContent).toContain('taking too long')
  await act(async () => root.unmount())
})
