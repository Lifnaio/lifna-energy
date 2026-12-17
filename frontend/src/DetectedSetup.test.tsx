// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {DetectedSetup,TariffHistory} from './Octopus'

it('summarises what was found in the account and the tariff history',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const status:any={configured:true,connected:true,state:'ready',message:'',last_success:null,progress:null,jobs:[],capabilities:{},
  config:{property_id:'p1',device_id:'car',payment_method:'DIRECT_DEBIT',autofilled:['property_id','payment_method','device_id']},
  properties:[{id:'p1',label:'Fictional Home',moved_out_at:null,meters:[{direction:'import',serial_suffix:'0001',agreements:[{tariff_code:'E-1R-OLD-A',valid_from:'2025-01-01T00:00:00Z',valid_to:'2026-03-01T00:00:00Z'},{tariff_code:'E-1R-INTELLI-VAR-24-10-01-A',valid_from:'2026-03-01T00:00:00Z',valid_to:null}]}]}],
  devices:[{id:'car',name:'Fictional EV',type:'ELECTRIC_VEHICLES'}],automatic_schedules:[{tariff:'E-1R-INTELLI-VAR-24-10-01-A',start:'23:30',end:'05:30'}]}
 const history={message:'Fetched automatically.',payment_method_needed:false,meters:[{direction:'import',agreements:[{tariff_code:'E-1R-OLD-A',from:'2025-01-01T00:00:00Z',to:'2026-03-01T00:00:00Z',prices_stored:true,prices:{standard:{changes:[{from:'2025-01-01T00:00:00Z',to:'2025-07-01T00:00:00Z',pence:'24.5'},{from:'2025-07-01T00:00:00Z',to:null,pence:'22.1'}]}}}]}]}
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>history})))
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<><DetectedSetup status={status}/><TariffHistory/></>))
 expect(host.textContent).toContain('Fictional Home · detected')
 expect(host.textContent).toContain('E-1R-INTELLI-VAR-24-10-01-A · since 1 Mar 2026')
 expect(host.textContent).toContain('23:30–05:30 from Octopus terms')
 expect(host.textContent).toContain('Direct Debit · assumed')
 expect(host.textContent).toContain('Fictional EV · detected')
 expect(host.textContent).toContain('24.50p from 1 Jan 2025 → 22.10p from 1 Jul 2025')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
