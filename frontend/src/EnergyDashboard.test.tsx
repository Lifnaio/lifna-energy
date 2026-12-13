// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {EnergyCostChart} from './EnergyDashboard'
it('defaults to uncluttered purple bars with export below zero and an optional net overlay',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const current={complete:true,import_kwh:'10',export_kwh:'2',daily:[{date:'2026-10-01',intervals:96,unpriced:0,import:'3',standing:'.5',export:'1',net:'2.5'}]}
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<EnergyCostChart current={current} previous={current} compare={false} onCompare={()=>{}} group="month" onGroup={()=>{}}/>))
 expect(host.textContent).toContain('Monthly energy costs')
 const zero=Number(host.querySelector('[data-zero-axis]')!.getAttribute('y1'))
 expect(Number(host.querySelector('[data-series=export]')!.getAttribute('y'))).toBe(zero)
 expect(Number(host.querySelector('[data-series=import]')!.getAttribute('y'))).toBeLessThan(zero)
 expect(host.querySelector('[data-series=import]')!.getAttribute('fill')).toContain('url(#')
 expect(host.querySelectorAll('circle')).toHaveLength(0)
 const toggle=[...host.querySelectorAll('label')].find(l=>l.textContent==='Net cost')!.querySelector('input')!
 await act(async()=>toggle.click())
 expect(host.querySelectorAll('circle')).toHaveLength(1)
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
