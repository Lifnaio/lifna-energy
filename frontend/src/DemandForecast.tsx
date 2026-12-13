import {Disclosure} from './Disclosure'
const money=(v:string)=>new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(Number(v))
const energy=(v:string)=>new Intl.NumberFormat('en-GB',{maximumFractionDigits:1}).format(Number(v))
export function DemandInsights({value}:{value:any}){
 const price=value?.price
 return <section className="card demand-forecast" id="tomorrow"><header><h3>Tomorrow’s forecast</h3><p>{value?.target_date?new Date(value.target_date+'T12:00:00Z').toLocaleDateString('en-GB',{timeZone:'Europe/London',weekday:'short',day:'numeric',month:'short',year:'numeric'}):'A guide based on your recent electricity use.'}</p></header>
 {value?.available?<><div className="forecast-metrics"><div><span>Estimated import cost</span><strong>{price?.available?money(price.estimate_gbp):'Price pending'}</strong><small>Including standing charge · before export income</small></div><div><span>Expected grid import</span><strong>{energy(value.forecast_kwh)} <small>kWh</small></strong><small>Based on {value.sample_days} complete sample days</small></div></div>
 {price?.available?<p className="forecast-note">Indicative cost range: <strong>{price.range_gbp.map(money).join(' – ')}</strong>. Assumes electricity use is spread evenly through the day.{price.entered_tariff?' Uses your entered tariff where supplier prices are missing.':''}</p>:<p className="forecast-note">{price?.message||'Tariff prices are not available for this forecast yet.'}</p>}
 <p className="chart-note">Export income is not forecast, so this is not tomorrow’s net cost. Actual costs depend on when you use electricity.</p></>:<p>{value?.recommendation||'Import more complete days to see tomorrow’s estimate.'}</p>}
 <Disclosure title="How this estimate works" hint="See the history, assumptions and limits behind this forecast.">{value?.available&&<p>Observed demand range: {value.range_kwh.map(energy).join('–')} kWh. This is a sample range, not a guaranteed outcome.</p>}<p>{value?.method}</p><p>{price?.method}</p><p>{value?.limitations}</p><p>Whole-house grid import only—not measured heat-pump or EV consumption. No device settings are changed.</p></Disclosure></section>
}
