// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {NetCostSummary} from './NetCostSummary'

it('shows net totals after export with an explicit breakdown for both periods',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 const current={available:true,complete:true,net_gbp:'7.50',import_gbp:'10',standing_gbp:'.50',export_gbp:'3',import_kwh:'40',export_kwh:'20',expected_intervals:96,chart:[{priced:48}],export_chart:[{priced:48}]}
 await act(async()=>root.render(<NetCostSummary current={current} previous={{...current,net_gbp:'-2.00',export_gbp:'12.50'}}/>))
 const selected=host.querySelector('[aria-label="Selected period net cost"]')!
 expect(selected.querySelector('.net-cost-total')?.textContent).toBe('£7.50')
 expect(selected.textContent).toContain('Export income (deducted)£3.00')
 expect(selected.textContent).toContain('20 kWh')
 expect(host.querySelector('[aria-label="Previous equivalent period net cost"] .net-cost-total')?.textContent).toBe('-£2.00')
 await act(async()=>root.render(<NetCostSummary current={{...current,complete:false,export_chart:[{priced:0}],net_gbp:'10.50'}} previous={current}/>))
 expect(host.querySelector('[aria-label="Selected period net cost"]')?.textContent).toContain('Export income (deducted)Unavailable')
 expect(host.textContent).toContain('Partial net subtotal')
 expect(host.textContent).toContain('Missing readings or prices are not zero')
 await act(async()=>root.render(<NetCostSummary current={{...current,export_gbp:'0.00',export_pricing:{income_gbp:null,unpriced_kwh:'20'}}} previous={current}/>))
 expect(host.querySelector('[aria-label="Selected period net cost"]')?.textContent).toContain('Export income (deducted)Unavailable')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
