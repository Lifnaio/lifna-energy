import {it,expect} from 'vitest'
import {exportState} from './energyCostModel'
it('explains why export income has no figure',()=>{
 expect(exportState({available:true,export_meter:false,export_pricing:{income_gbp:null}}).value).toBe('No export meter')
 expect(exportState({available:true,export_meter:true,export_kwh:null,export_pricing:{income_gbp:null}}).value).toBe('Awaiting readings')
 expect(exportState({available:true,export_meter:true,export_kwh:'3.2',export_pricing:{income_gbp:null}}).value).toBe('Price unavailable')
 expect(exportState({available:true,export_meter:true,export_kwh:'3.2',export_pricing:{income_gbp:'0.48'}})).toEqual({value:null,detail:'3.2 kWh'})
})
