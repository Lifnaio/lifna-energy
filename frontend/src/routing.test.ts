// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest'
import { navigate, routePage, safeDestination, setFilter, readData } from './routing'
describe('URL routing regression',()=>{
 it('preserves Costs period and unrelated filters',()=>{navigate('/costs?period=week&from=2026-10-01');expect(routePage(location.pathname)).toBe('Costs');expect(location.search).toContain('period=week');setFilter('period','month');expect(location.search).toContain('from=2026-10-01')})
 it('preserves selected room and integration detail',()=>{navigate('/heating?room=living-room');expect(location.search).toBe('?room=living-room');navigate('/settings/integrations/octopus');expect(routePage(location.pathname)).toBe('Admin')})
 it('recognises unknown routes',()=>expect(routePage('/missing')).toBe('Not Found'))
 it('rejects external and protocol-relative return destinations',()=>{for(const value of ['https://evil.example','//evil.example','/\\evil.example','/login?returnTo=//evil.example'])expect(safeDestination(value)).toBe('/home');expect(safeDestination('/costs?period=week')).toBe('/costs?period=week')})
 it('deduplicates refreshes and only uses GET',async()=>{const mock=vi.fn().mockResolvedValue({ok:true,json:async()=>({available:false})});vi.stubGlobal('fetch',mock);await Promise.all([readData('/api/v1/dashboard'),readData('/api/v1/dashboard')]);expect(mock).toHaveBeenCalledTimes(1);expect(mock).toHaveBeenCalledWith('/api/v1/dashboard');vi.unstubAllGlobals()})
})
