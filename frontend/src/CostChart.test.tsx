// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {CostChart} from './CostChart'

it('renders rate stacks including standing charge and keeps EV allocation unavailable',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<CostChart bars={[{start:'a',label:'12 Oct',import_gbp:'1',import_kwh:'2',expected:2,received:2,priced:2,segments:{standard:{kwh:'1',gbp:'.8'},off_peak:{kwh:'1',gbp:'.2'},standing:{kwh:'0',gbp:'.5'}}}]}/>))
 expect(host.textContent).toContain('£1.50')
 expect(host.textContent).toContain('Standing charge')
 expect(host.textContent).toContain('Home-only and EV standard/off-peak billing allocations are unavailable')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Energy (kWh)')!.click())
 expect(host.textContent).toContain('2.0 kWh')
 expect(host.querySelector('.band-legend')?.textContent).not.toContain('Standing charge')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('shows both period totals without enabling comparison and never invents missing income',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<CostChart direction="export" totals={{kwh:'12.345',gbp:null,partial:true}} previousTotals={{kwh:'20',gbp:'3.75',partial:false}}/>))
 expect(host.querySelector('[aria-label="Selected period totals"]')?.textContent).toContain('12.345 kWh')
 expect(host.querySelector('[aria-label="Selected period totals"]')?.textContent).toContain('Unavailable')
 expect(host.querySelector('[aria-label="Previous equivalent period totals"]')?.textContent).toContain('£3.75')
 expect(host.textContent).toContain('Partial data')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('shows all seven weekdays without inventing future readings',async()=>{
 vi.useFakeTimers();vi.setSystemTime(new Date('2026-10-15T18:00Z'))
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<CostChart weekStart="2026-10-11T23:00Z" rangeEnd="2026-10-15T18:00Z"/>))
 expect(host.querySelectorAll('tbody tr').length).toBe(7)
 expect(host.textContent).toContain('18 Oct')
 expect(host.textContent).toContain('Not yet occurred')
 expect(host.textContent).toContain('No readings received')
 await act(async()=>root.unmount());vi.useRealTimers();vi.unstubAllGlobals()
})

it('labels export income and preserves unavailable prices',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<CostChart direction="export" bars={[{start:'a',label:'12 Oct',import_gbp:null,import_kwh:'2',expected:2,received:2,priced:0}]}/>))
 expect(host.textContent).toContain('Estimated export income')
 expect(host.textContent).toContain('Unavailable')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Energy (kWh)')!.click())
 expect(host.textContent).toContain('Exported electricity')
 expect(host.textContent).toContain('2.0 kWh')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('pairs calendar slots without shifting missing periods',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 const bar={start:'a',label:'12 Oct',slot:0,import_gbp:'2',import_kwh:'3',expected:2,received:2,priced:2}
 await act(async()=>root.render(<CostChart compare bars={[bar]} previous={[{...bar,start:'b',slot:1,label:'6 Oct',import_gbp:'4'}]}/>))
 const rows=host.querySelectorAll('tbody tr')
 expect(rows.length).toBe(2)
 expect(rows[0].textContent).toContain('Unavailable')
 expect(rows[1].textContent).toContain('6 Oct')
 expect(host.textContent).toContain('Paler bars: previous period')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})

it('shows gaps, accessible data and switches to real energy without fetching',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<CostChart bars={[{start:'a',label:'00:00 GMT',import_gbp:null,import_kwh:'2',expected:2,received:1,priced:0}]}/>))
 expect(host.querySelector('svg[role=img]')).not.toBeNull()
 expect(host.textContent).toContain('Unavailable')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Energy (kWh)')!.click())
 expect(host.textContent).toContain('2.0 kWh')
 expect(host.textContent).toContain('incomplete')
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
