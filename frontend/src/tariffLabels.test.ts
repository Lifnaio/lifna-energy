import {expect,it} from 'vitest'
import {agreementChoices,tariffName} from './tariffLabels'
it('uses readable names without treating the product launch date as the agreement date',()=>{
 expect(tariffName('E-1R-INTELLI-FLUX-EXPORT-23-07-14-G')).toBe('Intelligent Octopus Flux')
 expect(tariffName('E-FLAT2R-VAR-22-04-02-G')).toBe('Flexible Octopus · two-rate meter')
 const a={code:'E-1R-INTELLI-FLUX-EXPORT-23-07-14-G',direction:'export' as const,valid_from:'2026-09-01',valid_to:null}
 const choices=agreementChoices([a,a,{...a,valid_from:'2024-01-01',valid_to:'2024-03-01'}],Date.parse('2026-10-15'))
 expect(choices).toHaveLength(1)
 expect(choices[0].state).toBe('Current')
 expect(choices[0].dates).toContain('1 Sept 2026')
 expect(choices[0].dates).toContain('1 Jan 2024')
 expect(choices[0].label).not.toContain('23-07-14')
})
it('does not claim undated or future agreements are current',()=>{
 expect(agreementChoices([{code:'UNKNOWN',direction:'import'}])[0].state).toBe('Dates unavailable')
 expect(agreementChoices([{code:'UNKNOWN',direction:'import',valid_from:'2027-01-01'}],Date.parse('2026-10-15'))[0].state).toBe('Upcoming')
})
