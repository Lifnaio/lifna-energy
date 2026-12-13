// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {DemandInsights} from './DemandForecast'
it('shows a qualified forecast price and retains an honest missing-price state',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 const value={available:true,forecast_kwh:'22.23',range_kwh:['12.631','42.451'],sample_days:4,price:{available:true,estimate_gbp:'5.20',range_gbp:['2.50','12.80']}}
 await act(async()=>root.render(<DemandInsights value={value}/>))
 expect(host.textContent).toContain('£5.20')
 expect(host.textContent).toContain('22.2')
 expect(host.textContent).toContain('before export income')
 expect(host.textContent).toContain('spread evenly')
 expect(host.querySelector('details')?.hasAttribute('open')).toBe(false)
 await act(async()=>root.render(<DemandInsights value={{...value,price:{available:false,message:'Tomorrow’s prices are not fully available yet.'}}}/>))
 expect(host.textContent).toContain('Price pending')
 expect(host.textContent).not.toContain('£0.00')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
