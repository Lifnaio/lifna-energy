// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {TariffDetails} from './TariffDetails'
it('discloses missing export prices without claiming zero income',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<TariffDetails items={[{direction:'export',tariff_code:'FICTIONAL',current_pence:null,standing_pence:null,standing_source:'supplier',source:'unavailable',date:'2026-10-15',quotes:[],schedule:[{start:'2026-10-14T23:00Z',end:'2026-10-15T23:00Z',pence:null,source:'unavailable'}]}]}/>))
 expect(host.textContent).toContain('Current price unavailable')
 expect(host.textContent).toContain('Prices have not been retrieved')
 expect(host.textContent).not.toContain('0.00p')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
