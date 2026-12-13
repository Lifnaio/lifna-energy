import {Disclosure} from './Disclosure'
import {metrics} from './energyCostModel'
const money=(value:string|null|undefined)=>value==null?'Unavailable':new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(Number(value))

export function NetCostSummary({current,previous}:{current:any;previous:any}){
 return <section className="card" aria-label="Net electricity cost"><h3>Cost after export income</h3><p>Import cost + standing charges − export income. Estimated, not your supplier bill.</p><div className="chart-totals">
 {[['Selected period',current],['Previous equivalent period',previous]].map(([label,s])=>{
  const imported=s.chart?.some((b:any)=>b.priced>0),exported=s.export_chart?.some((b:any)=>b.priced>0)
  return <section key={label} aria-label={label+' net cost'}><h4>{label}</h4><strong className="net-cost-total">{money(metrics(s).net==null?null:s.net_gbp)}</strong><p>{s.complete?'Estimated net cost':'Partial net subtotal — not the full period cost'}</p><dl><div><dt>Import cost</dt><dd>{money(imported?s.import_gbp:null)}</dd></div><div><dt>Standing charges</dt><dd>{money(s.expected_intervals?s.standing_gbp:null)}</dd></div><div><dt>Export income (deducted)</dt><dd>{money(s.export_pricing?s.export_pricing.income_gbp:exported?s.export_gbp:null)}</dd></div><div><dt>Imported electricity</dt><dd>{s.import_kwh??'Unavailable'}{s.import_kwh!=null?' kWh':''}</dd></div><div><dt>Exported electricity</dt><dd>{s.export_kwh??'Unavailable'}{s.export_kwh!=null?' kWh':''}</dd></div></dl>{!s.complete&&<p>Only available charges and export credits are included. Missing readings or prices are not zero.</p>}</section>
 })}</div><Disclosure title="How complete are these costs?" hint="Check missing readings, prices and billing limitations.">{current.gaps?.map((gap:string)=><p key={gap}>{gap}</p>)}<p>Supplier-reported and reconciled billed costs are unavailable. Historical EV allocation is not inferred from today’s charging plan.</p></Disclosure></section>
}
