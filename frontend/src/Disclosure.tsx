import type {ReactNode} from 'react'

/** Native disclosure: keyboard operable, with its expanded state exposed by the browser. */
export function Disclosure({title,hint,children}:{title:string;hint:string;children:ReactNode}){
 return <details className="info-disclosure"><summary><span className="disclosure-copy"><strong>{title}</strong><span>{hint}</span></span><span className="disclosure-chevron" aria-hidden="true"/></summary><div className="disclosure-content">{children}</div></details>
}
