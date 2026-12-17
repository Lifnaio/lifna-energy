import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { readData, RouteLink, setFilter, useRoute } from './routing'
import './octopus.css'
import {TariffFallback,type Fallback} from './TariffFallback'
import { HistoryImport, HistoricalCosts, DemandInsights } from './History'

const base='/api/v1/integrations/octopus'
type Config={tariff_fallbacks?:Fallback[];property_id:string;device_id:string|null;backfill_days:number;overlap_days:number;sync_minutes:number;payment_method:string;billing_policy:string;off_peak_start?:string|null;off_peak_end?:string|null;policy_effective_from?:string|null;ev_charger_kw?:number|null;solar_kwp?:number|null}
type Status={configured:boolean;connected:boolean;state:string;message:string;last_success:string|null;progress:number|null;config:Partial<Config>;properties:{id:string;label:string;moved_out_at:string|null;meters:{direction:string;serial_suffix:string;agreements:{tariff_code:string;valid_from:string;valid_to:string|null}[]}[]}[];devices:{id:string;name:string;type:string}[];capabilities:Record<string,string>;jobs:{running:boolean;failures:number;next_attempt:number}[]}
type Cost={available:boolean;estimate:boolean;from:string;to:string;import_kwh:string|null;export_kwh:string|null;import_gbp:string;export_gbp:string;standing_gbp:string;net_gbp:string;complete:boolean;received_intervals:number;expected_intervals:number;priced_intervals:number;missing_intervals:number;gaps:string[];daily:{date:string;import:string;export:string;standing:string;net:string;unpriced:number;intervals:number}[]}
type Snapshot={status:Status;costs:Cost;tariff:{published_rates:{kind:string;rate_pence:string}[];unit_rate_pence:number|null;next_lowest_published:{start:string;end:string;rate_pence:string}|null;message:string};dispatch:{state:string;updated_at?:string;slots:{start:string;end:string;planned_kwh:string|null;type:string}[];actual_status:string};plan:{message:string};rewards:{message:string;manage_url:string}}
const money=(value:string)=>new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(Number(value))
const dateTime=(value:string)=>new Date(value).toLocaleString('en-GB',{timeZone:'Europe/London',dateStyle:'medium',timeStyle:'short'})
const label=(value:string)=>value.replaceAll('_',' ')
async function action(path:string,method:string,body?:unknown){
 const response=await fetch(base+path,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)})
 if(response.status===401)window.dispatchEvent(new Event('session-expired'))
 const result=await response.json()
 if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'Check the highlighted fields and try again.')
 return result
}
function useSnapshot<T>(path:string){
 const [data,setData]=useState<T|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const pending=useRef(false),generation=useRef(0)
 const load=useCallback(async()=>{if(pending.current)return;pending.current=true;setBusy(true);setError('');const version=generation.current;try{const result=await readData(path);if(version===generation.current)setData(result)}catch{if(version===generation.current)setError('Could not load the saved data. Check your connection and retry.')}finally{if(version===generation.current){pending.current=false;setBusy(false)}}},[path])
 useEffect(()=>{generation.current++;pending.current=false;setData(null);void load();return()=>{generation.current++}},[load])
 return {data,error,busy,load}
}
function UpdateStatus({status}:{status:Status}){return <p className="octopus-update" role="status">{!status.configured?'Connect your Octopus account to start importing readings.':status.jobs.some(j=>j.running)?`Syncing historical data${status.progress?` · ${status.progress} intervals processed`:''}…`:status.last_success?`Last successful meter update: ${dateTime(status.last_success)}`:'Waiting for initial sync.'} {status.jobs.some(j=>j.failures>0)&&'A retry is scheduled; previous data is retained.'}</p>}

export function OctopusSettings(){
 const snapshot=useSnapshot<Status>(base+'/status');const status=snapshot.data
 const [number,setNumber]=useState(''),[key,setKey]=useState(''),[config,setConfig]=useState<Config|null>(null)
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(''),[notice,setNotice]=useState(''),[error,setError]=useState('')
 const inFlight=useRef(false)
 useEffect(()=>{if(status&&!dirty)setConfig({property_id:'',device_id:null,backfill_days:90,overlap_days:7,sync_minutes:60,payment_method:'unknown',billing_policy:'unknown',...status.config})},[status,dirty])
 useEffect(()=>{if(!status?.configured)return;const timer=setInterval(()=>void snapshot.load(),5000);return()=>clearInterval(timer)},[status?.configured,snapshot.load])
 const run=async(name:string,work:()=>Promise<void>)=>{if(inFlight.current)return;inFlight.current=true;setBusy(name);setError('');setNotice('');try{await work();await snapshot.load()}catch(e){setError(e instanceof Error?e.message:'Request failed. Your input is retained.')}finally{inFlight.current=false;setBusy('')}}
 const save=(event:FormEvent)=>{event.preventDefault();void run('Saving and checking',async()=>{await action('/credentials','POST',{account_number:number,api_key:key});setNumber('');setKey('');setNotice('Credentials verified and encrypted. Select your property below if needed.');setDirty(false)})}
 const edit=(values:Partial<Config>)=>{setDirty(true);setConfig(previous=>({...previous!,...values}))}
 return <div className="octopus-settings">
 <section><h3>Connect your account</h3><p>Enter your account number and API key. lifnaEnergy then finds your meters, tariffs, prices and price changes, and keeps them up to date on every sync.</p><p>Get your API key from <a href="https://octopus.energy/dashboard/new/accounts/personal-details/api-access/" target="_blank" rel="noreferrer">Octopus Developer settings</a>. Use your account number, not your email. Never enter your Octopus password.</p>
 {status?.configured&&<p className="saved-note">API key saved · •••••••• · {status.connected?'Account verified':'Connection needs attention'}.</p>}
 <CollapseIf open={!status?.configured} summary="Replace account number or API key"><form onSubmit={save} className="octopus-form"><label>Account number<input autoComplete="off" value={number} onChange={e=>setNumber(e.target.value)} required maxLength={120}/></label><label>API key<input type="password" autoComplete="new-password" value={key} onChange={e=>setKey(e.target.value)} required maxLength={512} aria-describedby="octopus-feedback"/></label>
 <div className="inline-actions"><button type="button" className="secondary-button" disabled={!!busy||!number.trim()||!key.trim()} onClick={()=>void run('Testing connection',async()=>{await action('/test','POST',{account_number:number,api_key:key});setNotice('Connection verified. These details are not saved yet.')})}>Test connection</button><button className="primary-button" disabled={!!busy||!number.trim()||!key.trim()}>Save connection</button></div></form>
 {(number||key)&&<small>Unsaved credentials. Failed checks will not replace your saved key.</small>}</CollapseIf></section>
 <div id="octopus-feedback" aria-live="polite">{busy&&<p>{busy}…</p>}{(error||snapshot.error)&&<p role="alert" className="form-error">{error||snapshot.error} Your entries are retained.</p>}{notice&&<p>{notice}</p>}</div>
 {status&&<><UpdateStatus status={status}/>{status.configured&&<DetectedSetup status={status}/>}{status.configured&&<TariffHistory/>}<details className="saved-note"><summary>Technical details</summary><section><h3>Capabilities</h3><dl className="capability-grid">{Object.entries(status.capabilities).map(([name,state])=><div key={name}><dt>{label(name)}</dt><dd>{label(state)}</dd></div>)}</dl><p>Account verification does not mean every optional service is available.</p></section></details>
 {status.configured&&config&&<form onSubmit={event=>{event.preventDefault();void run('Saving settings',async()=>{await action('/config','PUT',config);setDirty(false);setNotice('Settings saved. Background sync is scheduled.')})}}><details><summary>Change detected settings</summary><p>Only needed if something above is wrong. Anything you change here is kept and never filled in again automatically.</p>
 <section><h3>Home and charger</h3><label>Property<select value={config.property_id} onChange={e=>edit({property_id:e.target.value})} required><option value="">Choose a property</option>{status.properties.map(p=><option key={p.id} value={p.id}>{p.label}{p.moved_out_at?' · moved out':''}</option>)}</select></label>
 {status.properties.find(p=>p.id===config.property_id)?.meters.map((meter,index)=><p key={index}>{meter.direction==='export'?'Export':'Import'} meter · ending {meter.serial_suffix} · {meter.agreements.length} tariff agreement(s)</p>)}
 <label>EV or charger for planned charging<select value={config.device_id||''} onChange={e=>edit({device_id:e.target.value||null})}><option value="">No device selected</option>{status.devices.filter(d=>['ELECTRIC_VEHICLES','ELECTRIC_VEHICLE','CHARGE_POINTS','CHARGE_POINT'].includes(d.type)||/vehicle|charge/i.test(d.type)).map(d=><option key={d.id} value={d.id}>{d.name} · {label(d.type)}</option>)}</select></label><small>Confirm your device. Octopus remains the scheduling authority; lifnaEnergy cannot start Boost or change charging targets.</small></section>
 <section><h3>Billing</h3><label>Payment method<select value={config.payment_method} onChange={e=>edit({payment_method:e.target.value})}><option value="unknown">Not confirmed — ambiguous rates stay unpriced</option><option value="DIRECT_DEBIT">Direct Debit</option><option value="NON_DIRECT_DEBIT">Not Direct Debit</option></select></label><label>Billing arrangement<select value={config.billing_policy} onChange={e=>edit({billing_policy:e.target.value})}><option value="unknown">Not yet confirmed</option><option value="published-meter">Published meter tariff</option><option value="intelligent-unallocated">Intelligent Octopus</option></select></label><details><summary>Confirm household off-peak hours</summary><p>Only needed for day/night rate resources. Copy the household hours and effective date from your tariff terms. These establish a baseline estimate, not EV allowance or bonus eligibility.</p><label>Off-peak starts (London time)<input type="time" value={config.off_peak_start||''} onChange={e=>edit({off_peak_start:e.target.value||null})}/></label><label>Off-peak ends (London time)<input type="time" value={config.off_peak_end||''} onChange={e=>edit({off_peak_end:e.target.value||null})}/></label><label>These hours apply from<input type="date" value={config.policy_effective_from||''} onChange={e=>edit({policy_effective_from:e.target.value||null})}/></label></details><p>Confirm against your Octopus account. Planned slots do not prove bonus household rates or allowance use. Supplier allocation of Home/EV is not available; the Usage page estimates the EV share from your meter.</p></section>
 <section><h3>Home equipment for estimates</h3><label>EV charger power (kW)<input type="number" min={1} max={22} step={0.1} placeholder="7" value={config.ev_charger_kw??''} onChange={e=>edit({ev_charger_kw:e.target.value?Number(e.target.value):null})}/></label><small>Used to spot EV charging in your half-hourly readings. Leave blank for a typical 7 kW home charger.</small><label>Solar array size (kWp)<input type="number" min={0.1} max={50} step={0.1} value={config.solar_kwp??''} onChange={e=>edit({solar_kwp:e.target.value?Number(e.target.value):null})}/></label><small>Used to estimate generation on sunny days. Leave blank if you have no panels.</small></section>
 <details><summary>Advanced sync settings</summary><label>Initial history (days)<input type="number" min={1} max={365} value={config.backfill_days} onChange={e=>edit({backfill_days:Number(e.target.value)})}/></label><label>Refresh interval (minutes)<input type="number" min={15} max={1440} value={config.sync_minutes} onChange={e=>edit({sync_minutes:Number(e.target.value)})}/></label><label>Recheck recent history (days)<input type="number" min={1} max={30} value={config.overlap_days} onChange={e=>edit({overlap_days:Number(e.target.value)})}/></label><p>Recent readings are rechecked for corrections. Dispatch polling is shared and limited to one confirmed device every three minutes or slower.</p></details>
 <TariffFallback rows={config.tariff_fallbacks||[]} agreements={(status.properties.find(p=>p.id===config.property_id)?.meters||[]).flatMap(m=>m.agreements.map(a=>({code:a.tariff_code,direction:m.direction as 'import'|'export',valid_from:a.valid_from,valid_to:a.valid_to})))} onChange={tariff_fallbacks=>edit({tariff_fallbacks})}/>
 </details>{dirty&&<><p role="status">Unsaved settings</p><button className="primary-button" disabled={!!busy||!config.property_id}>Save settings</button></>}</form>}
 {status.configured&&<details className="saved-note"><summary>How off-peak hours are found</summary><AutomaticSchedules status={status}/></details>}
 {status.configured&&<HistoryImport/>}
 <div className="inline-actions"><button className="secondary-button" disabled={!!busy||!status.configured} onClick={()=>void run('Requesting sync',async()=>{const result=await action('/sync','POST');setNotice(result.message)})}>Refresh supplier data</button><button className="secondary-button" disabled={!!busy||!status.configured} onClick={()=>void run('Disconnecting',async()=>{await action('/credentials','DELETE');setNotice('Disconnected. Historical records remain local.');setDirty(false)})}>Disconnect</button></div>
 <p>Disconnect removes the saved key. It does not delete historical records or change any equipment settings.</p></>}
 </div>
}

function CollapseIf({open,summary,children}:{open:boolean;summary:string;children:ReactNode}){return open?<>{children}</>:<details><summary>{summary}</summary>{children}</details>}

const PAYMENT:Record<string,string>={DIRECT_DEBIT:'Direct Debit',NON_DIRECT_DEBIT:'Not Direct Debit',unknown:'Not set'}
const shortDate=(value:string|null)=>value?new Date(value).toLocaleDateString('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',year:'numeric'}):'now'
/** What lifnaEnergy found in the Octopus account, so setup needs nothing else typed in. */
export function DetectedSetup({status}:{status:Status&{automatic_schedules?:{tariff:string;start:string;end:string}[]}}){
 const config=status.config as Partial<Config>&{autofilled?:string[]}
 const property=status.properties.find(p=>p.id===config.property_id)
 const auto=(key:string)=>config.autofilled?.includes(key)?' · detected':''
 const current=(property?.meters||[]).map(m=>({direction:m.direction,agreement:[...m.agreements].sort((a,b)=>(b.valid_from||'').localeCompare(a.valid_from||''))[0]})).filter(m=>m.agreement)
 const device=status.devices.find(d=>d.id===config.device_id)
 const schedule=status.automatic_schedules?.[0]
 return <section className="saved-note detected-setup"><h3>Found in your Octopus account</h3>
  {!property?<p>{status.properties.length>1?'Several properties are on this account. Choose yours under “Change detected settings”.':'Waiting for the first sync to find your property.'}</p>:<dl className="capability-grid">
   <div><dt>Property</dt><dd>{property.label}{auto('property_id')}</dd></div>
   {current.map(m=><div key={m.direction}><dt>{m.direction==='export'?'Export tariff':'Import tariff'}</dt><dd>{m.agreement.tariff_code} · since {shortDate(m.agreement.valid_from)}</dd></div>)}
   <div><dt>Off-peak hours</dt><dd>{config.off_peak_start&&config.off_peak_end?`${config.off_peak_start}–${config.off_peak_end} (your hours)`:schedule?`${schedule.start}–${schedule.end} from Octopus terms`:'From Octopus half-hourly prices'}</dd></div>
   <div><dt>Payment method</dt><dd>{PAYMENT[config.payment_method||'unknown']}{config.autofilled?.includes('payment_method')?' · assumed, change below if not':''}</dd></div>
   <div><dt>EV charger</dt><dd>{device?device.name+auto('device_id'):'None found'}</dd></div>
  </dl>}
  <p>Prices and tariff changes are fetched automatically. Change any of this under “Change detected settings”.</p>
 </section>
}

type PriceChange={from:string|null;to:string|null;pence:string}
type History={meters:{direction:string;agreements:{tariff_code:string;from:string|null;to:string|null;prices_stored:boolean;prices:Record<string,{changes?:PriceChange[];variable?:boolean;monthly?:{month:string;min_pence:string;avg_pence:string;max_pence:string}[]}>}[]}[];message:string;payment_method_needed:boolean}
const KIND:Record<string,string>={standard:'Unit rate',day:'Day rate',night:'Night rate',standing:'Standing charge'}
export function TariffHistory(){
 const [data,setData]=useState<History|null>(null)
 useEffect(()=>{let active=true;readData(base+'/tariff-history').then(r=>{if(active)setData(r)}).catch(()=>{});return()=>{active=false}},[])
 if(!data||!data.meters.length)return null
 return <details className="saved-note tariff-history"><summary>Tariff and price history</summary><p>{data.message}</p>
  {data.meters.map(meter=><div key={meter.direction}><h4>{meter.direction==='export'?'Export':'Import'}</h4>{[...meter.agreements].reverse().map(a=><div key={a.tariff_code+a.from}><p><b>{a.tariff_code}</b> · {shortDate(a.from)} – {a.to?shortDate(a.to):'now'}</p>
   {!a.prices_stored?<small>No prices stored for this period yet. Import history in the section below to fetch them.</small>:<ul>{Object.entries(a.prices).map(([kind,p])=><li key={kind}>{KIND[kind]||kind}: {p.variable?<>changes every half-hour · {p.monthly!.slice(-3).map(m=>`${m.month} avg ${Number(m.avg_pence).toFixed(2)}p`).join(', ')}</>:p.changes!.map(c=>`${Number(c.pence).toFixed(2)}p${kind==='standing'?'/day':''} from ${shortDate(c.from)}`).join(' → ')}</li>)}</ul>}</div>)}</div>)}
 </details>
}

function AutomaticSchedules({status}:{status:Status & {automatic_schedules?:{tariff:string;start:string;end:string;effective_from:string;source:string}[]}}){
 return <section className="saved-note"><h3>Automatic off-peak detection</h3><p>Timestamped Octopus prices take priority. For recognised day/night tariffs, lifnaEnergy uses dated supplier terms automatically—no hours need entering.</p>{status.automatic_schedules?.map(s=><p key={s.tariff}><strong>{s.start}–{s.end} · London time</strong><br/>{s.tariff} · published-terms baseline from {s.effective_from}. <a href={s.source} target="_blank" rel="noreferrer">Octopus source</a></p>)}<p>{status.config.off_peak_start?'Your saved manual hours take priority over the published-terms fallback. Clear them to use automatic detection.':'Manual hours are only a fallback for schedules we cannot verify.'} Older history before verified terms remains unpriced unless timestamped prices or confirmed hours are available. Intelligent EV allocation and extra smart slots are not included in this baseline.</p></section>
}

export const OctopusCosts=HistoricalCosts
export function LegacyOctopusCosts(){
 const route=useRoute(),period=['today','week','month'].includes(route.searchParams.get('period')||'')?route.searchParams.get('period')!:'today',date=route.searchParams.get('date')||''
 const {data,error,busy,load}=useSnapshot<Snapshot>(base+'/data?'+new URLSearchParams({period,...(date?{date}:{})}))
 const [message,setMessage]=useState('');const [requesting,setRequesting]=useState(false)
 const refresh=async()=>{if(requesting)return;setRequesting(true);try{const result=await action('/sync','POST');setMessage(result.message);await load()}catch(e){setMessage(e instanceof Error?e.message:'Could not request sync.')}finally{setRequesting(false)}}
 useEffect(()=>{if(!data?.status.configured)return;const timer=setInterval(()=>void load(),10000);return()=>clearInterval(timer)},[data?.status.configured,load])
 return <main className="octopus-costs"><header className="page-header"><h2>Your energy costs</h2><p>Historical supplier readings · published meter-rate estimate, not a bill.</p><button className="refresh-button" disabled={busy||requesting} onClick={refresh}>{busy||requesting?'Refreshing…':'Refresh latest data'}</button><p role="status">{message}</p></header>
 <div className="segmented" role="tablist" aria-label="Cost period">{['today','week','month'].map(value=><button role="tab" aria-selected={period===value} className={period===value?'selected':''} key={value} onClick={()=>setFilter('period',value)}>{value[0].toUpperCase()+value.slice(1)}</button>)}</div><label className="cost-date">Report through date<input type="date" value={date} onChange={e=>setFilter('date',e.target.value)}/><small>Week starts Monday; month starts on the first. Dates use Europe/London.</small></label>
 {error&&<p role="alert">{error} <button onClick={load}>Retry</button></p>}
 {!data&&!error&&<p role="status">Loading stored readings…</p>}
 {data&&<><UpdateStatus status={data.status}/>{!data.costs.available?<section className="card"><h3>No supplier intervals for this period yet</h3><p>Missing readings are not zero. Initial sync runs in the background; supplier data may arrive a day or more late.</p><RouteLink href="/settings/integrations/octopus">Check Octopus connection</RouteLink></section>:<section className="card"><h3>{money(data.costs.net_gbp)}</h3><p>{data.costs.complete?'Estimated net cost':'Partial cost subtotal — not the full period cost'}</p><dl className="capability-grid"><div><dt>Import</dt><dd>{money(data.costs.import_gbp)} · {data.costs.import_kwh??'Unknown'} kWh</dd></div><div><dt>Standing charges</dt><dd>{money(data.costs.standing_gbp)}</dd></div><div><dt>Export income</dt><dd>−{money(data.costs.export_gbp)} · {data.costs.export_kwh??'Unknown'} kWh</dd></div></dl><p>{data.costs.received_intervals} of {data.costs.expected_intervals} expected intervals · {data.costs.priced_intervals} priced · {data.costs.complete?'Interval coverage complete':'Incomplete'}</p></section>}
 <section className="card"><h3>Daily breakdown</h3>{data.costs.daily.length?<div className="cost-table"><table><caption>GBP · available historical intervals, not forecasts</caption><thead><tr><th>Date</th><th>Import</th><th>Standing</th><th>Export income</th><th>Net estimate</th></tr></thead><tbody>{data.costs.daily.map(day=><tr key={day.date}><th>{day.date}{day.unpriced?' *':''}</th><td>{money(day.import)}</td><td>{money(day.standing)}</td><td>{money(day.export)}</td><td>{money(day.net)}</td></tr>)}</tbody></table></div>:<p>No historical charges have been retrieved.</p>}<details><summary>How this estimate is calculated</summary><ul>{data.costs.gaps.map(gap=><li key={gap}>{gap}</li>)}</ul><p>Import + standing charges − export income. Rewards and equipment energy flows are not added to meter totals.</p></details></section>
 <section className="card"><h3>Rewards are separate</h3><p>{data.rewards.message}</p><a href={data.rewards.manage_url} target="_blank" rel="noreferrer">Manage in Octopus ↗</a></section></>}
 </main>
}

export function OctopusHome(){
 const {data,error,load}=useSnapshot<Snapshot>(base+'/data')
 if(error)return <section className="card"><p>{error}</p><button onClick={load}>Retry energy data</button></section>
 if(!data)return <section className="card" role="status">Loading energy summary…</section>
 const slot=data.tariff.next_lowest_published
 return <><section className="card"><h3>Octopus energy overview</h3><UpdateStatus status={data.status}/><p>{data.costs.available?`${money(data.costs.net_gbp)} estimated net cost today from available readings`:'Today’s supplier readings are not available yet.'}</p><p>{slot?`Lowest published period: ${dateTime(slot.start)}–${dateTime(slot.end)} · ${slot.rate_pence}p/kWh`:'Next cheap period is not verified.'}</p><small>{data.tariff.message}</small>{data.tariff.published_rates.length>0&&<details><summary>Published home and EV rates</summary><ul>{data.tariff.published_rates.map((rate,index)=><li key={index}>{label(rate.kind)}: {rate.rate_pence}p/kWh</li>)}</ul><p>EV rates are not applied to whole-house consumption. Allocation and eligibility are required for an exact split.</p></details>}<RouteLink href="/costs">View costs and completeness →</RouteLink></section>
 <section className="card"><h3>EV charging · managed by Octopus</h3><p>Actual charging: unknown — no verified telemetry connected.</p>{data.dispatch.state==='available'?data.dispatch.slots.length?<ul>{data.dispatch.slots.map((s,index)=><li key={index}>{dateTime(s.start)}–{dateTime(s.end)} · {s.type} · {s.planned_kwh??'Unknown'} kWh planned, not measured</li>)}</ul>:<p>No planned dispatches currently published. This is not necessarily an error.</p>:<p>Planned charging: {label(data.dispatch.state)}. Select a discovered device in Settings.</p>}<RouteLink href="/settings/integrations/octopus">Manage Octopus connection →</RouteLink></section>
 <section className="card"><h3>{new Date().getHours()>=18?'Tonight’s':'Today’s'} plan</h3><p>{data.plan.message}</p></section><DemandInsights value={(data as any).insights}/></>
}
