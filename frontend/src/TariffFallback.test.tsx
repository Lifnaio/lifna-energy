// @vitest-environment jsdom
import {act,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {expect,it,vi} from 'vitest'
import {TariffFallback,type Fallback} from './TariffFallback'
it('adds scoped blank fallback without invented rates and allows removal',async()=>{
 vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT',true)
 const host=document.createElement('div'),root=createRoot(host)
 function Form(){const [rows,setRows]=useState<Fallback[]>([]);return <TariffFallback rows={rows} onChange={setRows} agreements={[{code:'FICTIONAL',direction:'export'}]}/>}
 await act(async()=>root.render(<Form/>))
 await act(async()=>host.querySelector('button')!.click())
 expect(host.querySelector('select')?.value).toBe('export|')
 expect(host.querySelector<HTMLInputElement>('input[type=number]')?.value).toBe('')
 expect(host.querySelectorAll('input[type=date]').length).toBe(2)
 await act(async()=>[...host.querySelectorAll('button')].find(b=>b.textContent==='Remove fallback 1')!.click())
 expect(host.querySelector('fieldset')).toBeNull()
 await act(async()=>root.unmount());vi.unstubAllGlobals()
})
