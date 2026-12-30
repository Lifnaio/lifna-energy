// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { MoveFromCloud, MoveToHome, moveProgress } from './HomeMove'

const show = async (node: React.ReactNode, answers: Record<string, unknown>) => {
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => ({ ok: true, json: async () => answers[`${init?.method ?? 'GET'} ${path}`] })))
  const host = document.createElement('div')
  await act(async () => { createRoot(host).render(node) })
  return host
}
afterEach(() => vi.unstubAllGlobals())

it('describes progress', () => {
  expect(moveProgress({ step: 'connect', total: null })).toContain('Connecting')
  expect(moveProgress({ step: 'history', copied: 50, total: 200 })).toBe('Copying your history: 25%')
  expect(moveProgress({ step: 'switch', copied: 1, total: 1 })).toBe('Switching over…')
})

it('creates a move code in the cloud app only', async () => {
  const host = await show(<><MoveToHome /><MoveFromCloud /></>, { 'GET /api/v1/home-sync/move': { role: 'cloud', moved_at: null }, 'POST /api/v1/home-sync/move/code': { code: 'secret-token' } })
  expect(host.textContent).not.toContain('Move from the cloud')
  await act(async () => { host.querySelector('button')!.click() })
  expect(host.querySelector('input')!.value).toMatch(/^lifnamove1\..+\.secret-token$/)
})

it('shows a failed move and lets it be tried again', async () => {
  const host = await show(<MoveFromCloud />, { 'GET /api/v1/home-sync/move': { role: 'home', state: 'failed', error: 'Could not reach the cloud app.' } })
  expect(host.querySelector('[role=alert]')!.textContent).toContain('Could not reach')
  expect(host.querySelector('form')).not.toBeNull()
})
