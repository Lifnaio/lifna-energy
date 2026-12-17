// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { OctopusCosts } from './Octopus'
import { navigate } from './routing'
import { HistoryImport } from './History'

const status={configured:false,connected:false,jobs:[],last_success:null}
const snapshot={status,costs:{available:false,daily:[],gaps:[],received_intervals:0,expected_intervals:0},comparison:{from:'2026-10-05',to:'2026-10-08'},rewards:{message:'Manage rewards in Octopus',manage_url:'https://octopus.energy/dashboard/'}}
afterEach(()=>{vi.unstubAllGlobals();document.body.replaceChildren()})
it('refreshes only supplier sync and reads while retaining period and date',async()=>{
 navigate('/costs?period=week&date=2026-10-14')
 const fetch=vi.fn().mockImplementation(async(path:string)=>({ok:true,json:async()=>path.endsWith('/sync')?{message:'Queued'}:snapshot}))
 vi.stubGlobal('fetch',fetch);vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host)
 await act(async()=>{root.render(<OctopusCosts/>)});
 expect(host.querySelector('[aria-selected="true"]')?.textContent).toBe('Week')
 expect((host.querySelector('input[type=date]') as HTMLInputElement).value).toBe('2026-10-14')
 await act(async()=>([...host.querySelectorAll('label')].find(l=>l.textContent==='Previous net cost')!.querySelector('input') as HTMLInputElement).click())
 expect(location.search).toContain('compare=previous')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Export')!.click())
 expect(location.search).toContain('flow=export')
 expect(host.textContent).toContain('Estimated export income')
 const button=[...host.querySelectorAll('button')].find(b=>b.textContent==='Refresh latest data')!
 await act(async()=>{button.click()})
 expect(location.pathname+location.search).toBe('/costs?period=week&date=2026-10-14&compare=previous&flow=export')
 expect(fetch.mock.calls.some(([path,options])=>path.endsWith('/sync')&&options.method==='POST')).toBe(true)
 expect(fetch.mock.calls.every(([path])=>!String(path).includes('control')&&!String(path).includes('credentials'))).toBe(true)
 await act(async()=>root.unmount())
})

it('offers twelve months by default and sends pause/resume actions without device commands',async()=>{
 const job={state:'not_started',completed_batches:0,total_batches:0,batches:[]}
 const fetch=vi.fn().mockImplementation(async(path:string,options?:any)=>{if(options?.method==='POST'){job.state=path.endsWith('/pause')?'paused':path.endsWith('/resume')?'running':'running';job.total_batches=52}return {ok:true,json:async()=>({...job})}})
 vi.stubGlobal('fetch',fetch);vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host)
 await act(async()=>root.render(<HistoryImport/>))
 expect((host.querySelector('select') as HTMLSelectElement).value).toBe('12months')
 await act(async()=>host.querySelector('form')!.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})))
 expect(fetch.mock.calls.some(([path,options])=>path.endsWith('/history')&&options?.body?.includes('12months'))).toBe(true)
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Pause import')!.click())
 expect(host.textContent).toContain('paused')
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Resume import')!.click())
 expect(host.textContent).toContain('running')
 expect(fetch.mock.calls.every(([path])=>!path.includes('/control'))).toBe(true)
 await act(async()=>root.unmount())
})

it('retains a custom historical range and navigates previous periods through the URL',async()=>{
 navigate('/costs?period=custom&start=2026-02-01&date=2026-03-31')
 vi.stubGlobal('fetch',vi.fn(async()=>({ok:true,json:async()=>snapshot})));vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div');document.body.append(host);const root=createRoot(host)
 await act(async()=>root.render(<OctopusCosts/>))
 expect([...host.querySelectorAll<HTMLInputElement>('input[type=date]')].map(i=>i.value)).toEqual(['2026-02-01','2026-03-31'])
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Month')!.click())
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.getAttribute('aria-label')==='Previous period')!.click())
 expect(new URL(location.href).searchParams.get('date')).toBe('2026-02-28')
 expect(new URL(location.href).searchParams.get('period')).toBe('month')
 await act(async()=>root.unmount())
})
