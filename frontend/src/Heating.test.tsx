// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {afterEach,expect,it,vi} from 'vitest'
import {HeatPumpCosts,HeatPumpPanel,SeasonalCop,TemperatureChart,comfortState,costText} from './Heating'

const fresh={observed_at:'2026-12-17T15:30:00Z',stale:false}
const summary={connected:true,zones:[{name:'Living room',temperature_c:20.5,target_c:21,...fresh}],
 outdoor:{value:4.2,...fresh},flow:{value:38,...fresh},hot_water:{temperature:{value:48,...fresh},target:{value:50,...fresh}},power_w:820,
 days:[{date:'2026-12-17',electric_kwh:0.83,heat_kwh:3.02,cop:3.64,cost_gbp:0.21,unpriced_kwh:0,modes:[{mode:'Heating',electric_kwh:0.83,heat_kwh:3.02}]},
  {date:'2026-12-16',electric_kwh:null,heat_kwh:null,cop:null,cost_gbp:null,unpriced_kwh:0,modes:[]}],energy_through:'2026-12-17T15:00:00Z'}

function stubFetch(body:unknown){vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>body})))}
async function render(node:React.ReactNode){
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(node))
 return {host,root}
}
afterEach(()=>vi.unstubAllGlobals())

it('shows live Vaillant readings, today and the last seven days',async()=>{
 stubFetch(summary)
 const {host,root}=await render(<HeatPumpPanel fallback={<p>not connected</p>}/>)
 expect(host.textContent).toContain('Living room')
 expect(host.textContent).toContain('20.5°C')
 expect(host.textContent).toContain('Vaillant setpoint 21.0°C')
 expect(host.querySelector('.room-list li')?.className).toBe('state-comfortable')
 expect(host.textContent).toContain('820 W')
 expect(host.textContent).toContain('3.6')
 expect(host.textContent).toContain('£0.21')
 expect(host.querySelectorAll('.hp-days tbody tr').length).toBe(2)
 expect(host.textContent).not.toContain('not connected')
 await act(async()=>root.unmount())
})

it('judges rooms against the comfort target, not the high Vaillant setpoint',async()=>{
 vi.stubGlobal('fetch',vi.fn(async(url:string)=>({ok:true,json:async()=>String(url).includes('comfort/settings')?{target_c:20,band_c:0.3}:{...summary,zones:[{name:'Attic',temperature_c:20.7,target_c:26,...fresh}]}})))
 const {host,root}=await render(<HeatPumpPanel fallback={<p>not connected</p>}/>)
 expect(host.querySelector('.room-list li')?.className).toBe('state-warm')
 expect(host.querySelector('.room-chip')?.textContent).toBe('0.7° warm')
 expect(host.textContent).toContain('Vaillant setpoint 26.0°C')
 expect(host.textContent).toContain('0.7° above target')
 await act(async()=>root.unmount())
})

it('says why heat pump electricity could not be priced',async()=>{
 stubFetch({...summary,days:[{...summary.days[0],cost_gbp:null,unpriced_kwh:0.83}],pricing:{reason:'missing_rates',message:'Octopus rates are not available for some hours; downloaded rates end at 13 Dec 23:30.'}})
 const {host,root}=await render(<HeatPumpPanel fallback={<p>not connected</p>}/>)
 expect(host.textContent).toContain('No rates yet')
 expect(host.textContent).toContain('downloaded rates end at 13 Dec 23:30')
 await act(async()=>root.unmount())
})

it('falls back to the existing screen when no heat pump is connected',async()=>{
 stubFetch({connected:false})
 const {host,root}=await render(<HeatPumpPanel fallback={<p>not connected</p>}/>)
 expect(host.textContent).toBe('not connected')
 await act(async()=>root.unmount())
})

it('shows heat pump cost for the period as a share of import cost',async()=>{
 stubFetch({connected:true,electric_kwh:10,heat_kwh:35,cop:3.5,cost_gbp:2.5,unpriced_kwh:0,average_pence:25,energy_through:'2026-12-17T15:00:00Z',
  modes:[{mode:'Heating',electric_kwh:8,heat_kwh:30,cost_gbp:2},{mode:'Hot water',electric_kwh:2,heat_kwh:5,cost_gbp:0.5}]})
 const {host,root}=await render(<HeatPumpCosts period="week" date="2026-12-17" importGbp={10}/>)
 expect(host.textContent).toContain('£2.50')
 expect(host.textContent).toContain('About 25% of your import cost')
 expect(host.textContent).toContain('Average 25.0p/kWh')
 expect(host.textContent).toContain('Hot water: £0.50')
 expect(String((globalThis.fetch as any).mock.calls[0][0])).toBe('/api/v1/heating/costs?period=week&date=2026-12-17')
 await act(async()=>root.unmount())
})

it('hides the cost card without a heat pump and labels unpriced energy',async()=>{
 stubFetch({connected:false})
 const {host,root}=await render(<HeatPumpCosts period="day" date="2026-12-17"/>)
 expect(host.textContent).toBe('')
 expect(costText(null,1.2)).toBe('No rates yet')
 expect(costText(1,0.5)).toBe('£1.00 + 0.5 kWh unpriced')
 await act(async()=>root.unmount())
})

it('shows seasonal COP as building up until a full year is covered',async()=>{
 const seasonal={scop:3.42,electric_kwh:820,heat_kwh:2804,since:'2026-10-01T00:00:00Z',days:77,complete:false,
  modes:[{mode:'Heating',scop:3.6,electric_kwh:700,heat_kwh:2520},{mode:'Hot water',scop:2.37,electric_kwh:120,heat_kwh:284}]}
 const {host,root}=await render(<SeasonalCop seasonal={seasonal}/>)
 expect(host.textContent).toContain('SCOP so far (77 days)')
 expect(host.textContent).toContain('3.42')
 expect(host.textContent).toContain('Hot water2.37')
 expect(host.textContent).toContain('Still building up')
 await act(async()=>root.render(<SeasonalCop seasonal={{...seasonal,days:365,complete:true}}/>))
 expect(host.textContent).toContain('SCOP, last 12 months')
 expect(host.textContent).not.toContain('Still building up')
 await act(async()=>root.unmount())
})

it('says whether the house is comfortable', () => {
 expect(comfortState(20.8, 21).key).toBe('comfortable')
 expect(comfortState(19.4, 21).label).toBe('1.6° below target')
 expect(comfortState(22, 21).key).toBe('warm')
 expect(comfortState(undefined, 21).key).toBe('unknown')
})

it('shows the comfort dial, heat pump status and the temperature chart', async () => {
 stubFetch({...summary,temperatures:{from:'2026-12-16T16:00:00Z',to:'2026-12-17T16:00:00Z',points:[
  {at:'2026-12-17T14:00:00Z',inside:20.1,target:21,outdoor:4},{at:'2026-12-17T14:15:00Z',inside:20.4,target:21,outdoor:4.2}]}})
 const {host,root}=await render(<HeatPumpPanel fallback={<p>not connected</p>}/>)
 expect(host.querySelector('.comfort-dial')?.getAttribute('aria-label')).toBe('Inside 20.5°C, target 21.0°C')
 expect(host.textContent).toContain('Comfortable')
 expect(host.textContent).toContain('Heat pump running · 820 W')
 expect(host.querySelector('.temp-chart .line-inside')?.getAttribute('d')).toMatch(/^M/)
 await act(async()=>root.unmount())
})

it('waits for readings before drawing the chart', async () => {
 const {host,root}=await render(<TemperatureChart data={{from:'a',to:'b',points:[]}}/>)
 expect(host.textContent).toContain('appears once a few readings have arrived')
 await act(async()=>root.unmount())
})
