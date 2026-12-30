import { HeatPumpCosts } from './Heating'
import {useState,useEffect,useRef,useCallback} from 'react'
import {readData,useRoute,navigate,RouteLink} from './routing'
import {CostChart} from './CostChart'
import {TariffDetails} from './TariffDetails'
import {EnergyOverview,EnergyCostChart,CostsAndForecast,SourceInsights} from './EnergyDashboard'
import {Disclosure} from './Disclosure'
import {CostPeriodControls} from './CostPeriodControls'
import { PageHeader } from './ui'
export {DemandInsights} from './DemandForecast'

const base='/api/v1/integrations/octopus'
const localDate=(value:string)=>new Date(value).toLocaleDateString('en-GB',{timeZone:'Europe/London',dateStyle:'medium'})
const day=(d:Date)=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`
export function useData(path:string,poll=false){
 const [data,setData]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const pending=useRef(false),generation=useRef(0)
 const load=useCallback(async()=>{if(pending.current)return;pending.current=true;setBusy(true);const version=generation.current;try{const value=await readData(path);if(version===generation.current){setData(value);setError('')}}catch{if(version===generation.current)setError('Unable to load this date range. Check the dates and retry.')}finally{if(version===generation.current){pending.current=false;setBusy(false)}}},[path])
 useEffect(()=>{generation.current++;pending.current=false;setData(null);void load();const timer=poll?setInterval(()=>void load(),10000):undefined;return()=>{generation.current++;clearInterval(timer)}},[load,poll])
 return {data,error,busy,load}
}
async function request(path:string,body?:unknown){
 const response=await fetch(base+path,{method:'POST',headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)})
 if(response.status===401)window.dispatchEvent(new Event('session-expired'))
 const value=await response.json();if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'Check the dates and try again.');return value
}

export function HistoryImport(){
 const [pricesOnly,setPricesOnly]=useState(false)
 const {data:job,error,load}=useData(base+'/history',true)
 const [mode,setMode]=useState('12months'),[start,setStart]=useState(''),[end,setEnd]=useState(day(new Date())),[busy,setBusy]=useState(false),[notice,setNotice]=useState('')
 const pending=useRef(false)
 async function run(action:string){if(pending.current)return;pending.current=true;setBusy(true);try{await request('/history'+(action?'/'+action:''),action?undefined:{mode,start:start||null,end,prices_only:pricesOnly});setNotice(action==='pause'||action==='cancel'?'Request saved. The current seven-day batch may finish first.':'Import scheduled. You can close this page; progress is saved on the server.');await load()}catch(e){setNotice(e instanceof Error?e.message:'Import failed; retry.')}finally{pending.current=false;setBusy(false)}}
 const active=job&&['running','paused','retrying'].includes(job.state)
 return <section className="history-import"><h3>Import your history</h3><p>Recent readings arrive first. Older history continues in the background, including when this page is closed.</p>
 <form onSubmit={e=>{e.preventDefault();void run('')}}><label>History to retrieve<select value={mode} onChange={e=>setMode(e.target.value)}><option value="3months">Last 3 months</option><option value="12months">Last 12 months (recommended)</option><option value="custom">Custom date range</option><option value="all">All available history</option></select></label>
 {mode==='custom'&&<div className="history-dates"><label>From<input type="date" required value={start} max={end} onChange={e=>setStart(e.target.value)}/></label><label>Through<input type="date" required value={end} min={start} max={day(new Date())} onChange={e=>setEnd(e.target.value)}/></label></div>}
 <label className="chart-compare"><input type="checkbox" checked={pricesOnly} onChange={e=>setPricesOnly(e.target.checked)}/>Retrieve missing export prices only (keep existing readings)</label><p><small>All available means retrievable data for your selected property and authorised meters—not unlimited retention.</small></p><button className="primary-button" disabled={busy||active}>{busy?'Working…':pricesOnly?'Retrieve missing export prices':'Start import'}</button></form>
 <p role="status">{notice||error}</p>{job&&job.state!=='not_started'&&<><p><strong>{job.state}</strong> · {job.completed_batches} / {job.total_batches} batches complete</p><progress aria-label="History import progress" max={job.total_batches||1} value={job.completed_batches}/><p>Requested: {job.requested_start}–{job.requested_end}</p><p>Readings retrieved: {job.imported_start?`${localDate(job.imported_start)}–${localDate(job.imported_end)}`:'No completed batch yet'}</p>
 <div className="inline-actions">{['running','retrying'].includes(job.state)&&<button className="secondary-button" disabled={busy} onClick={()=>run('pause')}>Pause import</button>}{['paused','cancelled'].includes(job.state)&&<button className="secondary-button" disabled={busy} onClick={()=>run('resume')}>Resume import</button>}{active&&<button className="secondary-button" disabled={busy} onClick={()=>run('cancel')}>Cancel remaining import</button>}<button className="secondary-button" disabled={busy} onClick={()=>run('retry')}>Retry failed or incomplete batches</button></div>
 <details><summary>Imported ranges and gaps</summary><p>Cancelled imports retain retrieved readings and checkpoints. Retry respects provider backoff. Missing intervals are not zero.</p><div className="cost-table"><table><thead><tr><th>From</th><th>Until (exclusive)</th><th>Status</th><th>Missing intervals</th><th>Unpriced data</th><th>Export prices added</th></tr></thead><tbody>{job.batches.map((b:any)=><tr key={b.start}><td>{b.start}</td><td>{b.end}</td><td>{b.state}{b.error?` · ${b.error}`:''}</td><td>{b.missing_intervals??'Not checked'}</td><td>{b.cost_complete?'No':b.state==='complete'?'Yes / check rates':'Not checked'}</td><td>{b.stored_rates??0}</td></tr>)}</tbody></table></div></details></>}
 </section>
}


/** Share of published half-hours received; half-hours Octopus hasn't published yet are left out. */
export function coverage(cost:{expected_intervals:number;received_intervals:number;pending_intervals?:number}){
 const due=cost.expected_intervals-(cost.pending_intervals||0)
 return due>0?Math.min(100,Math.round(cost.received_intervals/due*100)):cost.received_intervals>0?100:null
}
const hours=(intervals:number)=>intervals>=96?`${Math.round(intervals/48)} days`:`${Math.round(intervals/2)} hours`
export function HistoricalCosts(){
 const route=useRoute(),period=route.searchParams.get('period')||'today',selected=route.searchParams.get('date')||day(new Date()),start=route.searchParams.get('start')||selected
 const params=new URLSearchParams({period,date:selected,...(period==='custom'?{start}:{})})
 const {data,error,busy,load}=useData(base+'/data?'+params,true)
 const {data:sources}=useData('/api/v1/costs/sources?'+params)
 const [message,setMessage]=useState(''),[refreshing,setRefreshing]=useState(false);const pending=useRef(false)
 function filters(values:Record<string,string>){const url=new URL(route);for(const [key,value] of Object.entries(values))url.searchParams.set(key,value);navigate(url.pathname+url.search)}

 async function refresh(){if(pending.current)return;pending.current=true;setRefreshing(true);try{const value=await request('/sync');setMessage(value.message);await load()}catch(e){setMessage(e instanceof Error?e.message:'Refresh failed. Retry.')}finally{pending.current=false;setRefreshing(false)}}
 const cost=data?.costs,previous=data?.comparison,exporting=route.searchParams.get('flow')==='export'
 const chartTotals=(summary:any)=>{
  const rows=exporting?summary.export_chart:summary.chart
  const hasPrices=rows?.some((b:any)=>b.priced>0)
  return {kwh:(exporting?summary.export_kwh:summary.import_kwh)??null,gbp:exporting?(summary.export_pricing?summary.export_pricing.income_gbp:hasPrices?summary.export_gbp:null):hasPrices||Number(summary.standing_gbp)>0?(Number(summary.import_gbp||0)+Number(summary.standing_gbp||0)).toFixed(2):null,partial:!rows?.length||rows.some((b:any)=>b.received<b.expected||b.priced<b.received)}
 }
 const exportBars=(rows:any[]=[])=>rows.map(b=>({...b,import_kwh:b.export_kwh,import_gbp:b.export_gbp}))
 return <main className="octopus-costs"><PageHeader title="Your energy costs" subtitle="Estimated from your smart meter and Octopus prices. Your bill may differ slightly." actions={<button className="secondary-button" disabled={busy||refreshing} onClick={refresh}>{busy||refreshing?'Refreshing…':'Refresh latest data'}</button>}/>
 <p className="period-hint" role="status">{message}</p>
 <CostPeriodControls/>
 {error&&<p role="alert">{error} <button onClick={load}>Retry</button></p>}{!data&&!error&&<p role="status">Loading stored history…</p>}
 {data&&<><p className="chart-note">Last successful sync: {data.status.last_success?new Date(data.status.last_success).toLocaleString('en-GB'):'Not yet synced'}</p>{!data.status.configured&&<p><RouteLink href="/settings/integrations/octopus">Connect Octopus to retrieve history →</RouteLink></p>}
 <EnergyOverview data={data}/>
 <EnergyCostChart current={cost} previous={previous} compare={route.searchParams.get('compare')==='previous'} onCompare={enabled=>filters({compare:enabled?'previous':'none'})} group={['day','week','month'].includes(route.searchParams.get('group')||'')?route.searchParams.get('group') as 'day'|'week'|'month':period==='year'?'month':'day'} onGroup={group=>filters({group})}/>
 <CostsAndForecast data={data}/>
 <HeatPumpCosts period={period} date={selected} start={start} importGbp={cost?.import_gbp!=null?Number(cost.import_gbp):null}/>
 <SourceInsights cost={cost} ev={data.ev} sources={sources}/>
 <Disclosure title="Detailed import & export history" hint="Explore interval energy, tariff bands and previous-period charts.">
 <div className="chart-switch" aria-label="Electricity direction"><button aria-pressed={!exporting} onClick={()=>filters({flow:'import'})}>Import</button><button aria-pressed={exporting} onClick={()=>filters({flow:'export'})}>Export</button></div>
 {(cost.manual_price_count>0||previous.manual_price_count>0)&&<p className="saved-note" role="status">Estimated using your entered tariff where supplier prices are missing. This may affect the selected or previous period; it is not verified supplier billing.</p>}
 {exporting&&cost.export_pricing&&<p className="saved-note">{Number(cost.export_pricing.unpriced_kwh)>0?`${cost.export_pricing.unpriced_kwh} kWh awaiting historical prices. Income is incomplete.`:'All received export energy has a price.'} {cost.export_pricing.average_pence!==null&&`Average on priced energy: ${cost.export_pricing.average_pence}p/kWh.`} {Number(cost.export_pricing.manual_kwh)>0?'Includes opt-in entered tariff estimates.':'Calculated from supplier rates; not a reconciled payment.'} <RouteLink href="/settings/integrations/octopus">Retrieve missing export prices →</RouteLink></p>}
 <CostChart calendar={period==='month'||period==='year'?period:undefined} calendarStart={cost.from} totals={chartTotals(cost)} previousTotals={chartTotals(previous)} weekStart={period==='week'?cost.from:undefined} rangeEnd={cost.to} direction={exporting?'export':'import'} bars={exporting?exportBars(cost.export_chart):cost.chart} previous={exporting?exportBars(previous.export_chart):previous.chart} granularity={cost.chart_granularity} compare={route.searchParams.get('compare')==='previous'} onCompare={enabled=>filters({compare:enabled?'previous':'none'})} previousLabel={`Previous: ${localDate(previous.from)}–${localDate(new Date(new Date(previous.to).getTime()-1).toISOString())}`}/>

 </Disclosure>
 <div className="energy-secondary"><section className="card"><h3>Your tariffs</h3><p>Current supplier prices · not historical rates.</p>{data.tariff_details?.map((t:any)=><p key={t.direction}><b>{t.direction==='export'?'Electricity export':'Electricity import'}</b> · {t.current_pence==null?'Unavailable':Number(t.current_pence).toFixed(2)+'p/kWh'}</p>)}<Disclosure title="View tariff details" hint="Prices and time-of-use windows."><TariffDetails items={data.tariff_details}/></Disclosure></section><section className="card"><h3>Data status</h3><div className="coverage-display"><div className="coverage-ring" style={{'--coverage':(coverage(cost)??0)+'%'} as any}><strong>{coverage(cost)!=null?coverage(cost)+'%':'—'}</strong></div><div><b>{cost.complete?'Complete received data':cost.missing_intervals===0&&cost.received_intervals>0?'Up to date':'Partial coverage'}</b><p>{cost.pending_intervals?`Octopus publishes smart meter readings a day or two late, so the last ${hours(cost.pending_intervals)} aren’t counted as missing.`:'Reading coverage only. Missing prices can also affect totals.'}</p></div></div><Disclosure title="Data quality & calculations" hint="Review missing readings, prices and assumptions."><p>Import + standing charges − export income. Device allocations are not added again. Missing readings and prices are not zero.</p>{cost.gaps?.map((gap:string)=><p key={gap}>{gap}</p>)}<p>{cost.received_intervals} / {cost.expected_intervals} expected intervals received · {cost.priced_intervals} priced.</p></Disclosure></section><section className="card"><h3>History import</h3><p>{(data.history?.state||'not_started').replaceAll('_',' ').replace(/^./,(c:string)=>c.toUpperCase())} · {data.history?.completed_batches||0} / {data.history?.total_batches||0} batches</p><RouteLink href="/settings/integrations/octopus">Choose history and manage import →</RouteLink></section></div></>}
 </main>
}
