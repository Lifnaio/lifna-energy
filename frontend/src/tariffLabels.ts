export type AgreementChoice={code:string;direction:'import'|'export';valid_from?:string|null;valid_to?:string|null}
export function tariffName(code:string){
 const product=code.replace(/^E-[^-]+-/,'').replace(/-\d{2}-\d{2}-\d{2}-[A-Z]$/,'')
 const names:Record<string,string>={'INTELLI-FLUX-EXPORT':'Intelligent Octopus Flux','INTELLI-FLUX-IMPORT':'Intelligent Octopus Flux','FLUX-EXPORT':'Octopus Flux','FLUX-IMPORT':'Octopus Flux','INTELLI-VAR':'Intelligent Octopus Go','IOG-SMB-VAR':'Intelligent Octopus Go','VAR':'Flexible Octopus','AGILE':'Agile Octopus','GO':'Octopus Go'}
 return (names[product]||product.replaceAll('-',' '))+(code.startsWith('E-FLAT2R-')?' · two-rate meter':'')
}
export function agreementChoices(agreements:AgreementChoice[],now=Date.now()){
 const grouped=new Map<string,AgreementChoice[]>()
 for(const a of agreements){const key=a.direction+'|'+a.code;const list=grouped.get(key)||[];if(!list.some(b=>b.valid_from===a.valid_from&&b.valid_to===a.valid_to))list.push(a);grouped.set(key,list)}
 const date=(v:string)=>new Date(v).toLocaleDateString('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',year:'numeric'})
 return [...grouped.entries()].map(([key,periods])=>{
  const a=periods[0],known=periods.some(p=>p.valid_from||p.valid_to)
  const current=known&&periods.some(p=>(!p.valid_from||Date.parse(p.valid_from)<=now)&&(!p.valid_to||Date.parse(p.valid_to)>now))
  const upcoming=known&&periods.every(p=>p.valid_from&&Date.parse(p.valid_from)>now)
  const state=current?'Current':upcoming?'Upcoming':known?'Previous':'Dates unavailable'
  const dates=periods.map(p=>p.valid_from?`${date(p.valid_from)}${p.valid_to?' to '+date(p.valid_to):' onwards'}`:p.valid_to?'Until '+date(p.valid_to):'Dates unavailable').join('; ')
  return {...a,key,current,state,dates,label:`${tariffName(a.code)} · ${state} · ${dates}`}
 }).sort((a,b)=>Number(b.current)-Number(a.current)||a.label.localeCompare(b.label))
}
