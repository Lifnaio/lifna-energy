// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { answered, HouseholdQuestions, saveHouseholdAnswers, type HouseholdAnswers } from './HouseholdQuestions'

afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = '' })

function Harness({ seen }: { seen: (answers: HouseholdAnswers, skipped: boolean) => void }) {
  const [answers, setAnswers] = useState<HouseholdAnswers>({}); const [skipped, setSkipped] = useState(false)
  seen(answers, skipped)
  return <HouseholdQuestions step="Step 3 of 3" answers={answers} onChange={setAnswers} skipped={skipped} onSkip={setSkipped} />
}

async function mount() {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const host = document.createElement('div'); document.body.append(host)
  let latest: { answers: HouseholdAnswers; skipped: boolean } = { answers: {}, skipped: false }
  const root = createRoot(host)
  await act(async () => root.render(<Harness seen={(answers, skipped) => { latest = { answers, skipped } }} />))
  return { host, root, latest: () => latest }
}

const button = (host: HTMLElement, text: string) => [...host.querySelectorAll('button')].find(b => b.textContent === text) as HTMLButtonElement

it('asks optional questions and says answers need approval before changing anything', async () => {
  const { host, root, latest } = await mount()
  expect(host.textContent).toContain('Step 3 of 3 · Optional')
  expect(host.textContent).toContain("They don't change your plan or any device")
  await act(async () => button(host, 'Log burner').click())
  expect(host.textContent).toContain('Usually lit from')
  await act(async () => button(host, 'Meross').click())
  await act(async () => button(host, 'Feels the cold').click())
  await act(async () => button(host, 'Feels the cold').click())  // a second tap clears the answer
  expect(latest().answers).toEqual({ secondary_heat: 'log_burner', thermostats: ['meross'], feels: undefined })
  expect(host.textContent).toContain('2 of 10 questions answered')
  await act(async () => button(host, 'Skip these questions').click())
  expect(latest().skipped).toBe(true)
  expect(host.textContent).toContain('Nothing from this step will be saved')
  await act(async () => root.unmount())
})

it('saves only the questions that were answered', async () => {
  const fetchMock = vi.fn((_url: string, _init?: RequestInit) => Promise.resolve(new Response('{"saved":1}', { status: 200 })))
  vi.stubGlobal('fetch', fetchMock)
  expect(answered({ cold_rooms: '', thermostats: [], showers_per_day: 0 })).toEqual({ showers_per_day: 0 })
  expect(await saveHouseholdAnswers({ cold_rooms: 'Back bedroom', devices: [] })).toBe(true)
  const [url, init] = fetchMock.mock.calls[0]
  expect(url).toBe('/api/v1/onboarding/household')
  expect(JSON.parse(init!.body as string)).toEqual({ cold_rooms: 'Back bedroom' })
})
