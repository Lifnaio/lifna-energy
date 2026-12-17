import { expect, it } from 'vitest'
import { ago, homeSyncState, pairingCode } from './HomeSync'

it('describes how long ago a copy happened', () => {
  const now = Date.parse('2026-12-17T17:00:00Z')
  expect(ago(null, now)).toBe('not yet')
  expect(ago('2026-12-17T16:59:40Z', now)).toBe('just now')
  expect(ago('2026-12-17T16:45:00Z', now)).toBe('15 min ago')
  expect(ago('2026-12-17T14:00:00Z', now)).toBe('3 h ago')
})

it('packs the cloud address into one pairing code', () => {
  const code = pairingCode('https://lifna.example.com', 'abc_DEF-123')
  expect(code).toBe('lifna1.aHR0cHM6Ly9saWZuYS5leGFtcGxlLmNvbQ.abc_DEF-123')
  expect(code).not.toContain('=')
})

it('reports pairing status for the Home Assistant card', () => {
  const now = Date.parse('2026-12-17T17:40:00Z')
  expect(homeSyncState({ role: 'cloud', paired: false }, now).label).toBe('Not connected')
  expect(homeSyncState({ role: 'cloud', paired: true, last_seen: '2026-12-17T17:39:00Z' }, now)).toMatchObject({ connected: true, label: 'Connected' })
  expect(homeSyncState({ role: 'cloud', paired: true, last_seen: '2026-12-17T16:00:00Z' }, now).label).toBe('Needs attention')
  expect(homeSyncState({ role: 'home', connected: true, url: 'https://x', last_ok: '2026-12-17T17:39:30Z', last_sent: '2026-12-17T17:39:30Z', last_error: null }, now).label).toBe('Connected')
  expect(homeSyncState({ role: 'home', connected: true, url: 'https://x', last_ok: '2026-12-17T17:39:30Z', last_sent: null, last_error: null }, now).label).toBe('Needs attention')
  expect(homeSyncState({ role: 'home', connected: true, url: 'https://x', last_ok: null, last_error: 'offline' }, now).label).toBe('Needs attention')
})
