/** Display model only: supplier accounting stays on the server. Null is never zero. */
export const money=(value:number|null)=>value===null?'Unavailable':new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(value)
export function periodDays(s:any):number{
 if(!s?.from||!s?.to)return 0
 const local=(v:string)=>new Date(v).toLocaleDateString('sv-SE',{timeZone:'Europe/London'})
 const last=new Date(new Date(s.to).getTime()-1).toISOString()
 return Math.round((Date.parse(local(last))-Date.parse(local(s.from)))/86400000)+1
}
export function metrics(s:any){
 const days=periodDays(s)
 const imported=s?.chart?.some((b:any)=>b.priced>0)?Number(s.import_gbp):null
 const exported=s?.export_pricing?s.export_pricing.income_gbp==null?null:Number(s.export_pricing.income_gbp):s?.export_chart?.some((b:any)=>b.priced>0)?Number(s.export_gbp):null
 const standing=s?.chart?.some((b:any)=>b.segments?.standing?.gbp!=null)?Number(s.standing_gbp):null
 // Readings without any priced charge sum to £0.00 on the server; that is unknown, not free.
 const net=s?.available&&(imported!==null||standing!==null||exported!==null)?Number(s.net_gbp):null
 return {net,average:net!==null&&days?net/days:null,import:imported,export:exported,standing,days}
}
export function change(current:number|null,previous:number|null,complete:boolean){
 if(!complete||current===null||previous===null)return 'Comparison incomplete'
 const delta=current-previous
 return `${delta>0?'+':''}${money(delta)}${previous!==0?` (${delta>0?'+':''}${(delta/Math.abs(previous)*100).toFixed(0)}%)`:''}`
}
export type DailyCost={date:string;import:number|null;standing:number|null;export:number|null;net:number|null;partial:boolean}
export function dailyCosts(s:any,group:'day'|'week'|'month'):DailyCost[]{
 const groups=new Map<string,DailyCost>()
 for(const d of s?.daily||[]){
  const date=new Date(d.date+'T12:00:00Z')
  if(group==='week')date.setUTCDate(date.getUTCDate()-(date.getUTCDay()+6)%7)
  const key=group==='month'?d.date.slice(0,7)+'-01':date.toISOString().slice(0,10)
  const row=groups.get(key)||{date:key,import:null,standing:null,export:null,net:null,partial:false}
  // Daily API values are subtotals. Do not draw an unpriced bucket as zero.
  const usable=d.intervals>0&&d.unpriced===0
  const sourceAvailable=(field:string)=>field==='export'?s.export_kwh!=null:field==='import'?s.import_kwh!=null:true
  for(const field of ['import','standing','export','net'] as const){if(usable&&sourceAvailable(field)&&d[field]!=null)row[field]=(row[field]??0)+Number(d[field])}
  row.partial ||= !usable||!s.complete
  groups.set(key,row)
 }
 return [...groups.values()].sort((a,b)=>a.date.localeCompare(b.date))
}
export type DeviceInterval={start:string;end:string;kwh:number;ratePence:number|null;rateStart?:string;rateEnd?:string}
export type SourceEvidence={id:string;label:string;intervals:DeviceInterval[];provenance:string;kind:'allocated'|'avoided';validatedAvoidedCostModel?:boolean}
/** Future integration adapter: never add allocated/avoided amounts to grid totals. */
export function deviceAllocation(source:SourceEvidence){
 if(!source.provenance||!source.intervals.length||source.kind==='avoided'&&!source.validatedAvoidedCostModel)return null
 const rows=[...source.intervals].sort((a,b)=>Date.parse(a.start)-Date.parse(b.start))
 if(rows.some((r,i)=>!Number.isFinite(r.kwh)||r.kwh<0||!(Date.parse(r.end)>Date.parse(r.start))||i>0&&Date.parse(rows[i-1].end)>Date.parse(r.start)))return null
 const priced=rows.every(r=>r.ratePence!==null&&Number.isFinite(r.ratePence)&&r.rateStart&&r.rateEnd&&Date.parse(r.rateStart)<=Date.parse(r.start)&&Date.parse(r.rateEnd)>=Date.parse(r.end))
 return {kwh:rows.reduce((s,r)=>s+r.kwh,0),gbp:priced?rows.reduce((s,r)=>s+r.kwh*r.ratePence!/100,0):null,kind:source.kind}
}

/** Why export income has no figure, in words a household understands. */
export function exportState(s:any):{value:string|null;detail:string}{
 const m=metrics(s)
 if(m.export!==null)return {value:null,detail:s?.export_kwh!=null?`${s.export_kwh} kWh`:'Reduces your cost'}
 if(s?.export_meter===false)return {value:'No export meter',detail:'Octopus lists no export meter for this property'}
 if(s?.export_kwh==null)return {value:'Awaiting readings',detail:'Octopus usually publishes export readings a day or two late'}
 return {value:'Price unavailable',detail:`${s.export_kwh} kWh · export rate not published yet`}
}
