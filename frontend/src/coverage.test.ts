import {it,expect} from 'vitest'
import {coverage} from './History'
it('leaves half-hours Octopus has not published out of reading coverage',()=>{
 expect(coverage({expected_intervals:100,received_intervals:2})).toBe(2)
 expect(coverage({expected_intervals:100,received_intervals:50,pending_intervals:50})).toBe(100)
 expect(coverage({expected_intervals:30,received_intervals:0,pending_intervals:30})).toBeNull()
})
