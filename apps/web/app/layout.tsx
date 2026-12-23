import './style.css'
export const metadata = {title:'AIOps Sentinel · Overview'}
export default function Layout({children}:{children:React.ReactNode}){
 return <html lang="en"><body>{children}
  {process.env.NODE_ENV==='development'&&<a href="/progress" className="fixed bottom-4 right-4 underline">Build progress</a>}
 </body></html>
}
