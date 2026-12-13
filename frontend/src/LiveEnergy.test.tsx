// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {LiveEnergy} from './LiveEnergy'
it('hides stale power and preserves unavailable export and historical labels',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const snapshot={fresh:false,state:'stale',read_at:'2020-01-01T00:00Z',import_kw:'4',export_kw:null,export_supported:false,series:[],message:'Readings are stale.'}
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>snapshot})))
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<LiveEnergy historical={{costs:{available:false,import_kwh:null,export_kwh:null}}}/>))
 expect(host.textContent).toContain('Stale')
 expect(host.textContent).not.toContain('4.000 kW')
 expect(host.textContent).toContain('Live export telemetry is unavailable')
 expect(host.textContent).toContain('Today’s supplier history—not live totals')
 expect(host.textContent).toContain('Import: Unavailable')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
it('shows supported interval averages without interpreting counters as power',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const snapshot={fresh:true,state:'fresh',read_at:new Date().toISOString(),import_kw:'.424',export_kw:'0',export_supported:true,interval_seconds:60,series:[]}
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>snapshot})))
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<LiveEnergy/>))
 expect(host.textContent).toContain('0.424 kW');expect(host.textContent).toContain('Importing from grid')
 expect(host.textContent).toContain('Power averaged over 60 seconds')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
