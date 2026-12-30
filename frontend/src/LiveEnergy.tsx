import {useEffect,useRef,useState} from 'react'
import {readData,RouteLink} from './routing'
import {Disclosure} from './Disclosure'
const endpoint='/api/v1/integrations/octopus/live'
const kw=(v:unknown)=>v==null?'Unavailable':`${Number(v).toFixed(3)} kW`
export function LiveEnergy({historical}:{historical?:any}){
 const [data,setData]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[notice,setNotice]=useState('')
 const pending=useRef(false),lastRequest=useRef(0),mounted=useRef(true)
 async function load(request=false){
  if(pending.current||document.hidden)return
  pending.current=true;setBusy(true)
  try{
   if(request||Date.now()-lastRequest.current>=60000){
    const response=await fetch(endpoint+'/refresh',{method:'POST'})
    if(response.status===401)window.dispatchEvent(new Event('session-expired'))
    if(!response.ok)throw new Error('Refresh unavailable')
    lastRequest.current=Date.now()
   }
   const result=await readData(endpoint)
   if(mounted.current){setData(result);setError('');if(request)setNotice('Refresh requested. The shared 60-second interval and retry backoff still apply.')}
  }catch{if(mounted.current)setError('Unable to check live readings. Retry when connected.')}
  finally{pending.current=false;if(mounted.current)setBusy(false)}
 }
 useEffect(()=>{mounted.current=true;void load();const timer=setInterval(()=>void load(),15000);const resume=()=>{if(!document.hidden)void load()};document.addEventListener('visibilitychange',resume);return()=>{mounted.current=false;clearInterval(timer);document.removeEventListener('visibilitychange',resume)}},[])
 const fresh=!!data?.fresh&&!error&&data.read_at&&Date.now()-Date.parse(data.read_at)<=180000
 const incoming=fresh?data.import_kw:null,outgoing=fresh?data.export_kw:null
 const direction=incoming==null||outgoing==null?'Flow unavailable':Number(incoming)>0&&Number(outgoing)>0?'Import and export during interval':Number(outgoing)>0?'Exporting to grid':Number(incoming)>0?'Importing from grid':'No measured grid flow'
 const series=data?.series||[],max=Math.max(.1,...series.flatMap((p:any)=>[Number(p.import_kw||0),Number(p.export_kw||0)]))
 const first=series.length?Date.parse(series[0].read_at):0,last=series.length?Date.parse(series[series.length-1].read_at):0
 const londonDay=(v:string|number)=>new Date(v).toLocaleDateString('sv-SE',{timeZone:'Europe/London'})
 const cost=historical?.costs?.from&&londonDay(historical.costs.from)===londonDay(Date.now())?historical.costs:undefined
 const priced=cost?.priced_intervals>0||cost?.chart?.some((b:any)=>b.segments?.standing?.gbp!=null)
 return <section className="card live-energy" aria-label="Live grid energy"><div className="chart-heading"><div><h3>Live energy <span className={'system-status '+(fresh?'connection-ok':'')}>{fresh?'Recent reading':data?.state==='stale'||data?.fresh&&!fresh?'Stale':'Not live'}</span></h3><p>Octopus Home Mini · grid activity only</p></div><button className="refresh-button" disabled={busy} onClick={()=>load(true)}>{busy?'Checking…':'Refresh live readings'}</button></div>
 <div className="live-flow-metrics"><div className="grid-import"><span>↓ Grid import</span><strong>{kw(incoming)}</strong></div><div className="grid-export"><span>↑ Grid export</span><strong>{kw(outgoing)}</strong></div><div><span>Electricity flow</span><strong className="flow-direction">{direction}</strong></div></div>
 <p role="status">{error||data?.message||'Checking the Home Mini…'} {notice}</p>
 <p className="chart-note">Last meter reading: {data?.read_at?new Date(data.read_at).toLocaleString('en-GB',{timeZone:'Europe/London'}):'Not received'}{data?.interval_seconds?` · Power averaged over ${Math.round(data.interval_seconds)} seconds`:''}. Refreshed at most once per minute.</p>
 {data&&!data.export_supported&&<p>This meter doesn’t report live export. Historical export remains available in Costs.</p>}
 {series.length>0?<><svg viewBox="0 0 700 160" role="img" aria-label="Recent interval-average grid power: blue import and purple export. Exact readings below."><text x="0" y="14">{max.toFixed(2)} kW</text><line x1="65" x2="690" y1="135" y2="135" stroke="var(--line-strong)"/>{series.map((p:any,i:number)=>{const x=65+(Date.parse(p.read_at)-first)/Math.max(1,last-first)*615;return <g key={p.read_at}>{(['import','export'] as const).map((kind,j)=>p[kind+'_kw']==null?null:<line key={kind} x1={x+j*2} x2={x+j*2} y1="135" y2={135-Number(p[kind+'_kw'])/max*100} stroke={kind==='import'?'#3483a8':'var(--chart-primary)'} strokeWidth="3"><title>{p.read_at} · {kind} {kw(p[kind+'_kw'])}</title></line>)}{(i===0||i===series.length-1)&&<text x={x} y="155" textAnchor={i===0?'start':'end'}>{new Date(p.read_at).toLocaleTimeString('en-GB',{timeZone:'Europe/London',hour:'2-digit',minute:'2-digit'})}</text>}</g>})}</svg><p className="chart-note">Blue ↓ import · Purple ↑ export · recent recorded intervals, including older samples. Gaps are not interpolated.</p></>:<p className="chart-note">The chart appears after two readings, normally about a minute apart.</p>}
 <div className="live-today-totals"><h4>Today from Octopus (readings arrive a day late)</h4><p>Import: {cost?.import_kwh==null?'Unavailable':`${cost.import_kwh} kWh`} · Export: {cost?.export_kwh==null?'Unavailable':`${cost.export_kwh} kWh`}</p><p>Estimated net {cost?.complete?'cost':'partial subtotal'}: {cost?.available&&priced?new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(Number(cost.net_gbp)):'Unavailable'}. Includes available standing charges and export income.</p><small>Historical sync: {historical?.status?.last_success?new Date(historical.status.last_success).toLocaleString('en-GB',{timeZone:'Europe/London'}):'Not yet received'}. Supplier intervals may arrive later.</small></div>
 <Disclosure title="About live energy" hint="Freshness, measurement limits and recent readings."><p>Import/export kW are averages calculated from successive cumulative meter counters, not instantaneous readings. Counter resets and gaps over three minutes are excluded. Values older than three minutes are hidden from current flow.</p><p>The Mini measures grid activity, not solar generation, battery activity or individual device use. Telemetry is never added to historical meter energy or billing estimates. Polling pauses when this page is hidden; server interest expires after three minutes.</p><div className="cost-table"><table><thead><tr><th>London time</th><th>Import kW</th><th>Export kW</th></tr></thead><tbody>{series.slice(-30).map((p:any)=><tr key={p.read_at}><td>{new Date(p.read_at).toLocaleTimeString('en-GB',{timeZone:'Europe/London'})}</td><td>{kw(p.import_kw)}</td><td>{kw(p.export_kw)}</td></tr>)}</tbody></table></div><RouteLink href="/settings/integrations/octopus">Octopus connection settings →</RouteLink></Disclosure>
 </section>
}
