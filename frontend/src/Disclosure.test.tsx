// @vitest-environment jsdom
import {act} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {Disclosure} from './Disclosure'
it('starts closed and toggles without losing its content',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 await act(async()=>root.render(<Disclosure title="Chart readings" hint="See values and coverage"><p>Reading details</p></Disclosure>))
 const details=host.querySelector('details')!,summary=host.querySelector('summary')!
 expect(details.open).toBe(false)
 await act(async()=>summary.click())
 expect(details.open).toBe(true)
 expect(host.querySelector('.disclosure-content')?.textContent).toBe('Reading details')
 await act(async()=>summary.click())
 expect(details.open).toBe(false)
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
