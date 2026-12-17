import { expect, it } from 'vitest'
import { ago, pairingCode } from './HomeSync'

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
