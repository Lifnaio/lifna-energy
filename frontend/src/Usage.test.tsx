// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {it,expect,vi} from 'vitest'
import {UsageScreen,segments,type Bucket} from './Usage'
import {navigate,routePage} from './routing'

const day={period:'day',direction:'import',date:'2026-12-12',previous_date:'2026-12-11',next_date:'2026-12-13',granularity:'half_hour',meter_available:true,available:true,
 buckets:[{key:'a',label:'00:00',kwh:'2.5',gbp:'0.18',rate_pence:'7',band:'off_peak',ev_kwh:'2.3'},{key:'b',label:'12:00',kwh:'0.5',gbp:'0.15',rate_pence:'30',band:'peak',ev_kwh:'0'}],
 totals:{off_peak:{kwh:'2.5',gbp:'0.18',rate_pence:'7.00'},peak:{kwh:'0.5',gbp:'0.15',rate_pence:'30.00'}},kwh:'3.0',energy_gbp:'0.33',standing_gbp:'0.50',total_gbp:'0.83',
 complete:false,received_intervals:2,expected_intervals:48,band_basis:{kind:'clock_window',off_peak_start:'23:30',off_peak_end:'05:30'},
 ev:{kwh:'2.3',gbp:'0.17',home_kwh:'0.7',home_gbp:'0.66',charger_kw:'7',message:'Estimated from your meter.'}}
const forecast={available:true,heating:{available:true,source:'whole_home',basis:'Whole home.',message:'',week_kwh:70,week_cost_gbp:'17.50',rate_pence:25,model:{kwh_per_degree_day:3,base_kwh:5,r_squared:.9,days_used:30},
 days:[{date:'2026-12-14',mean_c:4,min_c:1,max_c:7,degree_days:11.5,kwh:34.5,range_kwh:[30,39],cost_gbp:'8.63'}]},
 solar:{available:true,best_day:'2026-12-15',week_kwh:12,generation_basis:'4 kWp.',message:'Plan flexible loads.',days:[{date:'2026-12-15',rating:'sunny',radiation_kwh_m2:1.5,sunshine_hours:5,kwh:4.8,value_gbp:'1.20'}]}}

it('splits a bar by band and scope, pricing the EV share pro rata',()=>{
 const bucket=day.buckets[0] as Bucket
 expect(segments(bucket,'all','kwh')).toEqual([{band:'off_peak',value:2.5}])
 expect(segments(bucket,'ev','kwh')).toEqual([{band:'ev',value:2.3}])
 expect(segments(bucket,'home','kwh')[0].value).toBeCloseTo(0.2)
 expect(segments(bucket,'ev','gbp')[0].value).toBeCloseTo(0.18*2.3/2.5)
 expect(segments({key:'w',label:'Mon',kwh:'3',bands:{peak:{kwh:'1',gbp:'0.30'},off_peak:{kwh:'2',gbp:'0.14'}}},'all','gbp').map(s=>s.band)).toEqual(['off_peak','peak'])
})

it('shows Octopus-style totals, peak/off-peak, EV split and the forecasts',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 navigate('/usage?period=day&date=2026-12-12')
 expect(routePage(location.pathname)).toBe('Usage')
 const fetch=vi.fn(async(path:string)=>({ok:true,json:async()=>path.includes('forecast')?forecast:day}));vi.stubGlobal('fetch',fetch)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<UsageScreen/>))
 expect(fetch.mock.calls.some(([p])=>String(p).includes('period=day'))).toBe(true)
 expect(host.textContent).toContain('Total cost (incl. standing charge)£0.83')
 expect(host.textContent).toContain('Off-peak2.50 kWh (£0.18)')
 expect(host.textContent).toContain('Off-peak is 23:30–05:30')
 expect(host.textContent).toContain('Unit rate (p/kWh)')
 expect(host.textContent).toContain('Heat pump cost forecast')
 expect(host.textContent).toContain('£17.50')
 expect(host.textContent).toContain('Sunny')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='EV')!.click())
 expect(host.textContent).toContain('EV charging cost£0.17')
 await act(async()=>(host.querySelector('[aria-label="Previous period"]') as HTMLButtonElement).click())
 expect(location.search).toContain('date=2026-12-11')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('shows net cost per day after export income',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 navigate('/usage?period=week&date=2026-12-12')
 const week={...day,period:'week',granularity:'day',buckets:[{key:'2026-12-11',label:'Fri 11 Dec',kwh:'10',bands:{peak:{kwh:'10',gbp:'3.00'}},net_gbp:'2.70',export_gbp:'0.80',standing_gbp:'0.50'},{key:'2026-12-12',label:'Sat 12 Dec',kwh:'8',bands:{peak:{kwh:'8',gbp:'2.40'}},net_gbp:null,export_gbp:null,standing_gbp:'0.50'}],
  export_meter:true,export_gbp:null,net_gbp:null,net_per_day_gbp:'2.70',net_days:1,
  net_daily:[{date:'2026-12-11',import_gbp:'3.00',standing_gbp:'0.50',export_gbp:'0.80',net_gbp:'2.70',awaiting_export:false},{date:'2026-12-12',import_gbp:null,standing_gbp:null,export_gbp:null,net_gbp:null,awaiting_export:true}]}
 vi.stubGlobal('fetch',vi.fn(async(path:string)=>({ok:true,json:async()=>path.includes('forecast')?forecast:week})))
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<UsageScreen/>))
 expect(host.textContent).toContain('Net cost after export')
 expect(host.textContent).toContain('£2.70 per day (average of 1 complete days)')
 const rows=[...host.querySelectorAll('.usage-table tbody tr')].map(r=>r.textContent)
 expect(rows[0]).toBe('Fri 11 Dec£3.00£0.50−£0.80£2.70')
 expect(rows[1]).toContain('Awaiting')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('marks today and this month as still filling up', async () => {
 const { isPartial } = await import('./Usage')
 expect(isPartial({ key: '2026-12-17', label: 'Thu', kwh: '1' }, 'day', '2026-12-17')).toBe(true)
 expect(isPartial({ key: '2026-12-16', label: 'Wed', kwh: '1' }, 'day', '2026-12-17')).toBe(false)
 expect(isPartial({ key: '2026-12', label: 'Dec', kwh: '1' }, 'month', '2026-12-17')).toBe(true)
 expect(isPartial({ key: 'a', label: '00:00', kwh: '1' }, 'half_hour', '2026-12-17')).toBe(false)
})
