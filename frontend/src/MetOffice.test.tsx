// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { MetOfficeSettings } from './MetOffice'

it('saves a key without showing it again and explains refusals', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
  const calls: any[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: any) => {
    calls.push([url, init?.method || 'GET'])
    if (init?.method === 'PUT') return { ok: false, json: async () => ({ detail: 'The Met Office did not accept this API key.' }) }
    return { ok: true, json: async () => ({ configured: false, connected: false, message: 'Add a key' }) }
  }))
  const host = document.body.appendChild(document.createElement('div')), root = createRoot(host)
  await act(async () => root.render(<MetOfficeSettings />))
  expect(host.textContent).toContain('Global Spot')
  const input = host.querySelector('input[type=password]') as HTMLInputElement
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => { setter.call(input, 'fictional-key-0123456789abcdef'); input.dispatchEvent(new Event('input', { bubbles: true })) })
  await act(async () => (host.querySelector('form') as HTMLFormElement).requestSubmit())
  expect(calls.at(-1)).toEqual(['/api/v1/integrations/met-office', 'PUT'])
  expect(host.textContent).toContain('did not accept this API key')
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})
