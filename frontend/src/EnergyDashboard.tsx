import {useId,useState} from 'react'
import {Disclosure} from './Disclosure'
import {DemandInsights} from './DemandForecast'
import {RouteLink} from './routing'
import {money,metrics,change,dailyCosts,exportState} from './energyCostModel'
import {EvSummary} from './EvCharging'

export function EnergyOverview({data}:{data:any}){
 const c=metrics(data.costs),p=metrics(data.comparison),complete=data.costs.complete&&data.comparison.complete
 const price=data.insights?.price
 const perDay=(v:number|null)=>v!==null&&c.days?`${money(v/c.days)} per day`:'Daily average unavailable'
 return <div className="energy-overview" aria-label="Cost summary">
 <section className="card overview-metric net-highlight"><h3>Net energy cost <span title="Import + standing charges − export income">ⓘ</span></h3><strong>{money(c.net)}</strong><small className="metric-comparison">{change(c.net,p.net,complete)}</small><b>{perDay(c.net)}</b>{data.costs.payment_method_needed?<small><RouteLink href="/settings/integrations/octopus">Choose your payment method</RouteLink> to price your usage.</small>:<small>{c.net===null?'Waiting for priced usage':data.costs.complete?'Estimated · complete received data':'Estimated · partial subtotal'}</small>}</section>
 <section className="card overview-metric"><h3>Import cost</h3><strong>{money(c.import)}</strong><b>{perDay(c.import)}</b><small>{money(c.standing)} standing charges separately</small></section>
 <section className="card overview-metric"><h3>Export income</h3><strong>{c.export===null?exportState(data.costs).value:money(-c.export)}</strong><small>{c.export===null?exportState(data.costs).detail:'Reduces your cost'}</small><b>{perDay(c.export)}</b></section>
 <section className="card overview-metric forecast-highlight"><h3><a href="#tomorrow">Tomorrow’s estimated cost <span aria-hidden="true">›</span></a></h3><strong>{money(price?.available?Number(price.estimate_gbp):null)}</strong><small>{data.insights?.available?`${Number(data.insights.forecast_kwh).toFixed(1)} kWh expected`:'More history needed'}</small><small>Import incl. standing · before export</small></section>
 </div>
}
export function EnergyCostChart({current,previous,compare,onCompare,group,onGroup}:{current:any;previous:any;compare:boolean;onCompare:(v:boolean)=>void;group:'day'|'week'|'month';onGroup:(v:string)=>void}){
 const [selected,setSelected]=useState<number|null>(null)
 const gradient=useId()
 const rows=dailyCosts(current,group),prior=dailyCosts(previous,group)
 const [visible,setVisible]=useState<Record<string,boolean>>({import:true,standing:true,export:true,net:false})
 const colors={import:'#6d28d9',standing:'#cbd5e1',export:'#c084fc',net:'#172033'}
 const values=rows.flatMap(r=>[visible.import?r.import:null,visible.standing?r.standing:null,visible.export&&r.export!==null?-r.export:null,visible.net?r.net:null]).filter((v):v is number=>v!==null)
 if(compare)values.push(...prior.flatMap(r=>r.net===null?[]:[r.net]))
 const top=Math.max(1,...rows.map(r=>(visible.import?(r.import??0):0)+(visible.standing?(r.standing??0):0)),...values),bottom=Math.min(0,...values),span=top-bottom
 const y=(v:number)=>220-(v-bottom)/span*180,step=660/Math.max(rows.length,1)
 const active=selected===null?null:rows[selected]
 return <section className="card unified-chart"><div className="chart-heading"><div><h3>{group==='month'?'Monthly':group==='week'?'Weekly':'Daily'} energy costs</h3><p>Import and standing charges above zero · export income underneath</p></div><div className="chart-switch" aria-label="Chart grouping">{(['day','week','month'] as const).map(g=><button key={g} aria-pressed={group===g} onClick={()=>{setSelected(null);onGroup(g)}}>{g==='day'?'Daily':g==='week'?'Weekly':'Monthly'}</button>)}</div></div>
 <div className="energy-chart-controls">{Object.entries(colors).map(([key,color])=><label key={key}><input type="checkbox" checked={visible[key]} onChange={e=>setVisible({...visible,[key]:e.target.checked})}/><span style={{background:color}}/>{key==='export'?'Export income':key==='standing'?'Standing charges':key==='import'?'Import cost':'Net cost'}</label>)}<label><input type="checkbox" checked={compare} onChange={e=>onCompare(e.target.checked)}/>Previous net cost</label></div>
 {!rows.length?<p>No cost history for this period. Import history or choose another date.</p>:<div className="unified-chart-scroll"><svg viewBox="0 0 760 275" role="img" aria-label="Energy costs by period. Bars show import and standing charges above zero, export credits below; dots show net cost. Exact values are in the table below.">
 <defs><linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#a78bfa"/><stop offset="100%" stopColor="#6d28d9"/></linearGradient></defs>
 {Array.from({length:5},(_,i)=>{const v=bottom+span*i/4;return <g key={i}><line x1="65" x2="725" y1={y(v)} y2={y(v)} stroke="#e2e5ec"/><text x="57" y={y(v)+4} textAnchor="end">{money(v)}</text></g>})}
 {rows.map((r,i)=>{const x=65+step*(i+.5),w=step*.76;return <g key={r.date} tabIndex={0} role="button" aria-label={`${r.date}: net ${money(r.net)}${r.partial?', partial':''}`} onFocus={()=>setSelected(i)} onMouseEnter={()=>setSelected(i)} onClick={()=>setSelected(i)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();setSelected(i)}}}>
 <rect x={x-step/2} y="35" width={step} height="195" fill={selected===i?'#faf5ff':'transparent'}/>
 {(['import','standing','export'] as const).map(k=>{if(!visible[k]||r[k]===null)return null;const base=k==='standing'&&visible.import?(r.import??0):0,v=k==='export'?-r[k]!:r[k]!;return <rect key={k} data-series={k} rx="2" x={x-w/2} width={w} y={Math.min(y(base),y(base+v))} height={Math.abs(y(base)-y(base+v))} fill={k==='import'?`url(#${gradient})`:colors[k]}/>})}
 {visible.net&&r.net!==null&&<circle cx={x} cy={y(r.net)} r="4" fill={colors.net}/>}
 {compare&&prior[i]?.net!=null&&<circle cx={x} cy={y(prior[i].net!)} r="5" fill="none" stroke="#64748b" strokeWidth="2"/>}
 {r.partial&&<path d={`M${x-4},232h8`} stroke="#ad7300" strokeWidth="3"/>}
 {(rows.length<12||i%Math.ceil(rows.length/10)===0)&&<text x={x} y="258" textAnchor="middle">{r.date.slice(5)}</text>}</g>})}
 <line data-zero-axis="true" x1="65" x2="725" y1={y(0)} y2={y(0)} stroke="#cbd5e1" strokeWidth="1.5" pointerEvents="none"/>
 {visible.net&&rows.map((r,i)=>i>0&&r.net!==null&&rows[i-1].net!==null?<line key={'net-'+r.date} x1={65+step*(i-.5)} y1={y(rows[i-1].net!)} x2={65+step*(i+.5)} y2={y(r.net)} stroke={colors.net} strokeWidth="2" pointerEvents="none"/>:null)}</svg></div>}
 <p className="chart-note" aria-live="polite">{active?`${active.date} · Import ${money(active.import)} · Standing ${money(active.standing)} · Export ${money(active.export)} · Net ${money(active.net)}`:'Select a bar for values. Hollow dots compare equivalent positions in the previous period.'}</p>
 <p className="chart-note">Amber marks partial data. Missing prices are not zero. All figures are reconstructed estimates, not your bill.</p>
 <Disclosure title="View chart values" hint="Accessible table of selected and previous period totals."><div className="cost-table"><table><thead><tr><th>Period</th><th>Import</th><th>Standing</th><th>Export income</th><th>Net</th>{compare&&<th>Previous net</th>}</tr></thead><tbody>{rows.map((r,i)=><tr key={r.date}><th>{r.date}{r.partial?' · partial':''}</th><td>{money(r.import)}</td><td>{money(r.standing)}</td><td>{money(r.export)}</td><td>{money(r.net)}</td>{compare&&<td>{money(prior[i]?.net??null)}</td>}</tr>)}</tbody></table></div></Disclosure></section>
}
export function CostsAndForecast({data}:{data:any}){
 const c=metrics(data.costs),p=metrics(data.comparison),complete=data.costs.complete&&data.comparison.complete
 return <div className="costs-forecast-grid"><section className="card"><h3>Period comparison</h3><p className="chart-note">Equivalent elapsed periods · {c.days} vs {p.days} calendar days</p><p className="chart-note">Previous: {new Date(data.comparison.from).toLocaleDateString('en-GB',{timeZone:'Europe/London'})}–{new Date(new Date(data.comparison.to).getTime()-1).toLocaleDateString('en-GB',{timeZone:'Europe/London'})}</p><div className="cost-table"><table><thead><tr><th>Cost</th><th>Selected</th><th>Previous</th><th>Change</th></tr></thead><tbody>{(['import','standing','export','net','average'] as const).map(k=><tr key={k}><th>{{import:'Import',standing:'Standing charges',export:'Export income',net:'Net cost',average:'Average / day'}[k]}</th><td>{money(c[k])}</td><td>{money(p[k])}</td><td>{change(c[k],p[k],complete)}</td></tr>)}</tbody></table></div>{!complete&&<p className="chart-note">Partial subtotals shown. Changes are withheld until both periods are complete.</p>}</section><DemandInsights value={data.insights}/></div>
}
const evValue=(p:any)=>p?.quality!=='estimate'?'Unavailable':p.cost_gbp!=null?money(Number(p.cost_gbp)):`${Number(p.kwh).toFixed(1)} kWh`
const evDetail=(p:any)=>p?.quality!=='estimate'?'No meter readings for this period yet':p.cost_gbp!=null?`${Number(p.kwh).toFixed(1)} kWh charged`:'Price awaiting Octopus rates'
const kwh=(v:unknown)=>v==null?'—':`${Number(v).toFixed(1)} kWh`
/** Heat pump card: metered heat pump electricity priced at the import rate (part of whole-home import). */
export function heatPumpSource(hp:any):[string,string]{
 if(!hp?.connected)return ['Unavailable','No heat pump energy readings']
 const detail=`${kwh(hp.electric_kwh)}${hp.cop!=null?` · COP ${Number(hp.cop).toFixed(1)}`:''}`
 if(hp.cost_gbp==null)return ['Unpriced',`${detail} · Octopus rates needed`]
 return [money(hp.cost_gbp)+(Number(hp.unpriced_kwh)>0?' +':''),detail]
}
/** Solar card: self-used solar valued at the import price it avoided. */
export function solarSource(solar:any):[string,string]{
 if(!solar?.connected)return ['Unavailable','Connect GivEnergy for solar readings']
 const detail=`${kwh(solar.self_used_kwh)} of ${kwh(solar.generated_kwh)} used at home`
 if(solar.avoided_gbp==null)return ['Unpriced',`${detail} · Octopus rates needed`]
 return [money(solar.avoided_gbp)+(Number(solar.unpriced_kwh)>0?' +':''),detail]
}
export function SourceInsights({cost,ev,sources}:{cost:any;ev?:any;sources?:any}){
 const m=metrics(cost)
 const hp=sources?.heat_pump,solar=sources?.solar
 const [hpValue,hpDetail]=sources?heatPumpSource(hp):['Checking…','']
 const [solarValue,solarDetail]=sources?solarSource(solar):['Checking…','']
 const insights:[string,string,string,boolean][]=[
  ['Heat pump',hp?.connected?`${kwh(hp.electric_kwh)} electricity → ${kwh(hp.heat_kwh)} heat${hp.cop!=null?` · COP ${Number(hp.cop).toFixed(1)}`:''}.`:'Dedicated electricity and heat-output telemetry are needed for running costs and COP.',hp?.connected?'Measured':'Telemetry unavailable',!!hp?.connected],
  ['Solar',solar?.connected?`${kwh(solar.generated_kwh)} generated, ${kwh(solar.self_used_kwh)} used at home${solar.self_use_pct!=null?` (${solar.self_use_pct}%)`:''}, ${kwh(solar.exported_kwh)} exported. Solar savings are not export income.`:'Generation and household consumption telemetry are needed for self-consumption and avoided-cost estimates. Solar savings are not export income.',solar?.connected?'Measured':'Telemetry unavailable',!!solar?.connected],
  ['Battery',solar?.connected?`${kwh(solar.battery_charged_kwh)} charged, ${kwh(solar.battery_discharged_kwh)} discharged. Savings need energy-origin data and are not estimated yet.`:'Time-aligned charging, discharge and energy-origin data are needed to estimate savings.',solar?.connected?'Measured':'Telemetry unavailable',!!solar?.connected],
 ]
 return <><section className="card source-panel"><h3>Cost by source <span className="muted">(selected period)</span></h3><p>Metered electricity costs and separately attributed system activity.</p><div className="source-grid">{[
 ['home','Whole home',money(m.import),cost.import_kwh==null?'Energy unavailable':`${cost.import_kwh} kWh`,'Includes any heat pump and EV use'],
 ['heating','Heat pump',hpValue,hpDetail,'Part of whole-home import, not an extra charge'],
 ['car','EV charging',evValue(ev?.current),evDetail(ev?.current),'Estimated from your meter · included in whole-home import'],
 ['solar','Solar (self-used)',solarValue,solarDetail,'Avoided import, not a bill credit'],
 ['grid-export','Export income',m.export===null?exportState(cost).value:money(-m.export),exportState(cost).detail,'Already deducted from net cost'],
 ].map(([icon,title,value,detail,hint])=><article className="source-card" key={title}><img src={'ui/icons/'+icon+'.svg'} alt=""/><h4>{title}</h4><strong>{value}</strong><span>{detail}</span><small>{hint}</small></article>)}</div><p className="chart-note">Source figures are not additive: the heat pump and EV charging are part of whole-home import, and solar's value is import it avoided at each half-hour's price. A + means some energy had no price yet. Export income and solar avoided costs are distinct.</p></section><section className="card device-panel">
 <div className="chart-heading"><div><h3>Device and system insights</h3><p>Performance and data availability for connected systems.</p></div><RouteLink href="/settings/integrations">Manage integrations →</RouteLink></div><div className="system-insights">{insights.map(([name,hint,label,ok])=><article key={name}><h4>{name}</h4><span className={'system-status'+(ok?' connection-ok':'')}>{label}</span><p>{hint}</p></article>)}<EvSummary value={ev}/></div></section></>
}
