// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { basePath, installFetchBase, stripBase, withBase } from './base'

afterEach(() => { delete window.__LIFNA_BASE__; vi.unstubAllGlobals() })

it('changes nothing without a prefix', () => {
  expect(withBase('/costs')).toBe('/costs')
  expect(stripBase('/costs')).toBe('/costs')
})

it('adds and removes the Home Assistant ingress prefix', () => {
  window.__LIFNA_BASE__ = '/api/hassio_ingress/abc'
  expect(withBase('/api/v1/heating')).toBe('/api/hassio_ingress/abc/api/v1/heating')
  expect(withBase('https://example.com/x')).toBe('https://example.com/x')
  expect(withBase('//example.com/x')).toBe('//example.com/x')
  expect(stripBase('/api/hassio_ingress/abc/costs')).toBe('/costs')
  expect(stripBase('/api/hassio_ingress/abc')).toBe('/')
  expect(stripBase('/api/hassio_ingress/abcd/costs')).toBe('/api/hassio_ingress/abcd/costs')
})

it('ignores an unsafe prefix', () => {
  window.__LIFNA_BASE__ = 'javascript:alert(1)'
  expect(basePath()).toBe('')
})

it('sends API calls to the prefixed address', async () => {
  const calls: unknown[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: unknown) => { calls.push(input); return new Response('{}') }))
  window.__LIFNA_BASE__ = '/api/hassio_ingress/abc'
  installFetchBase()
  await fetch('/api/v1/plugins')
  expect(calls).toEqual(['/api/hassio_ingress/abc/api/v1/plugins'])
})

it('navigates within the prefix', async () => {
  const { navigate } = await import('./routing')
  window.__LIFNA_BASE__ = '/api/hassio_ingress/abc'
  navigate('/heating')
  expect(location.pathname).toBe('/api/hassio_ingress/abc/heating')
})
