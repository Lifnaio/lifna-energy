// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {ImportBanner} from './ImportBanner'

it('shows import progress app-wide while running and hides when done',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true);vi.useFakeTimers()
 let job:any={state:'running',completed_batches:26,total_batches:239,requested_start:'2022-05-22',imported_start:'2026-09-18T00:00:00Z'}
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>job})))
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<ImportBanner interval={1000}/>))
 expect(host.textContent).toContain('Importing Octopus history')
 expect(host.textContent).toContain('26 of 239 weeks · back to 18 Sept 2026')
 expect(host.textContent).toContain('11%')
 expect(host.querySelector('a')?.getAttribute('href')).toBe('/settings/integrations/octopus')
 job={...job,state:'complete',completed_batches:239}
 await act(async()=>{await vi.advanceTimersByTimeAsync(1100)})
 expect(host.textContent).toBe('')
 await act(async()=>root.unmount());vi.useRealTimers();vi.unstubAllGlobals()
})
