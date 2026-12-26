import type {Metadata} from 'next'
import {applyTheme} from '@/lib/theme'
import './style.css'

export const metadata:Metadata={
 title:{default:'AIOps Sentinel',template:'%s · AIOps Sentinel'},
 description:'Finds problems in service logs, explains the likely cause and repairs only with your approval.',
}
export default function Layout({children}:{children:React.ReactNode}){
 return <html lang="en" suppressHydrationWarning>
  <head><script dangerouslySetInnerHTML={{__html:applyTheme}}/></head>
  <body>{children}
   {process.env.NODE_ENV==='development'&&<nav aria-label="Development" className="fixed bottom-0 right-0 flex gap-4 rounded-tl-md border bg-card px-3 py-1.5 text-meta">
    <a href="/design" className="underline">Design</a><a href="/progress" className="underline">Build progress</a></nav>}
  </body></html>
}
