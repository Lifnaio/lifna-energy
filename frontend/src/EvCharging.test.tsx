// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {EvCharging} from './EvCharging'
import {navigate,routePage} from './routing'
it('retains dates across native EV and Costs navigation without inventing charging history',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 navigate('/ev-charging?period=month&date=2026-10-15')
 expect(routePage(location.pathname)).toBe('EV Charging')
 const data={costs:{from:'2026-10-01',to:'2026-10-16'},ev:{schedule_state:'available',connection:'selected',slots:[{start:'2026-10-16T00:00Z',end:'2026-10-16T02:00Z',planned_kwh:'14',type:'SMART'}],next_charge:{start:'2026-10-16T00:00Z',end:'2026-10-16T02:00Z',planned_kwh:'14',type:'SMART'},current:{chart:[]}}}
 const fetch=vi.fn(async()=>({ok:true,json:async()=>data}));vi.stubGlobal('fetch',fetch)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<EvCharging/>))
 expect(host.querySelectorAll('.overview-metric')).toHaveLength(4)
 expect(host.textContent).toContain('14 kWh planned')
 expect(host.textContent).toContain('No verified historical sessions')
 const slot=host.querySelector('.ev-timeline button') as HTMLButtonElement
 await act(async()=>slot.click());expect(slot.getAttribute('aria-pressed')).toBe('true')
 expect(host.querySelector('a[href^="/costs"]')?.getAttribute('href')).toBe('/costs?period=month&date=2026-10-15')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='← Previous period')!.click())
 expect(location.search).toContain('date=2026-09-15')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
