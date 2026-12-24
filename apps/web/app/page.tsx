'use client'
import {useState,useEffect,useRef} from 'react'

import {Access,User} from './access'
import {Alerts} from './alerts'
import {Knowledge} from './knowledge'
import {Logs} from './logs'
import {Model} from './model'

type Service={name:string,latency:number,fault:boolean}
type Overview={threshold:number,source:'measured'|'simulated',services:Service[],incidents:{
 id:number,service:string,symptom:'latency'|'errors',latency:number,opened:number,resolved:number|null
}[]}
const faults=[['latency','Slow responses'],['cpu','High CPU'],['memory','High memory'],
 ['database','Slow database'],['connection','Connection failure'],['error','Application error']]
export default function Page(){
 return <Access>{user=><Dashboard user={user}/>}</Access>
}
function Dashboard({user}:{user:User}){
 const [data,setData]=useState<Overview>()
 const [busy,setBusy]=useState(false)
 const [error,setError]=useState(false)
 const [notice,setNotice]=useState('')
 const [chosen,setChosen]=useState<Record<string,string>>({})
 const version=useRef(0)
 async function sync(service?:Service){
  const id=++version.current
  if(service){setBusy(true);setNotice('')}
  try{
   const res=service?await fetch('/api/simulation/'+service.name,{
    method:'PUT',headers:{'X-Sentinel':'1','Content-Type':'application/json'},body:JSON.stringify({fault:service.fault?false:chosen[service.name]??'latency'})
   }):await fetch('/api/overview',{cache:'no-store'})
   if(service&&res.status===502){
    setNotice((await res.json()).detail+'. No measurement was recorded.')
    return
   }
   if(service&&res.status===409){
    setNotice((await res.json()).detail+'.')
    return
   }
   if(!res.ok)throw Error()
   const snapshot=await res.json()
   if(id===version.current){setData(snapshot);setError(false)}
  }catch{if(id===version.current)setError(true)}
  finally{if(service)setBusy(false)}
 }
 useEffect(()=>{
  if(busy)return
  sync()
  const timer=setInterval(()=>sync(),5000)
  return ()=>clearInterval(timer)
 },[busy])
 const count=data?.services.filter(s=>s.fault).length??0
 return <main className="max-w-6xl mx-auto px-5 pb-16">
  <header className="flex items-center gap-3 py-6 border-b border-slate-800">
   <svg width="34" height="34" viewBox="0 0 34 34" aria-hidden><rect width="34" height="34" rx="10" fill="#64edd0"/><path d="M4 18H11L15 8L20 26L24 18H30" stroke="#08151b" strokeWidth="2.6" fill="none"/></svg>
   <strong className="text-lg">AIOps Sentinel</strong><small className="ml-auto">LOCAL SANDBOX</small>
  </header>
  <h1 className="mt-12 text-4xl tracking-tight font-semibold">Service overview</h1>
  {error&&<p role="alert" className="warn">API unavailable. Data may be stale. Retrying…</p>}
  {notice&&<p role="alert" className="warn">{notice}</p>}
  {!data&&!error&&<p>Connecting…</p>}
  {data&&<>
   <p className="mt-3 mb-8">{data.source==='measured'?'Latency measured from demo services':'Simulated latency'} · Alert at {data.threshold} ms · Refreshes every 5 seconds</p>
   <div className="grid sm:grid-cols-3 gap-4">
    {data.services.map(s=><section key={s.name}>
     <div className="flex justify-between flex-wrap gap-2"><b>{s.name}</b><span className={s.fault?'warn':''}>● {s.fault?'Degraded':'Healthy'}</span></div>
     <div className="text-4xl my-6 tabular-nums">{s.latency} <small>ms</small></div>
     <div className="bg-slate-700 rounded mb-6"><div className="h-1.5 rounded" style={{width:Math.min(100,s.latency/data.threshold*100)+'%',background:s.fault?'#ff9778':'#64edd0'}}/></div>
     {user.role!=='viewer'&&<>
      {!s.fault&&<label className="mb-3">Fault<select aria-label={'Fault for '+s.name} disabled={busy||error}
       value={chosen[s.name]??'latency'} onChange={e=>setChosen({...chosen,[s.name]:e.target.value})}>
       {faults.map(([kind,label])=><option key={kind} value={kind}>{label}</option>)}</select></label>}
      <button disabled={busy||error} onClick={()=>sync(s)}>{s.fault?'Restore service':'Simulate fault'}</button>
     </>}
    </section>)}
   </div>
   <Alerts manage={user.role!=='viewer'}/>
   <h2 className="text-xl font-semibold mt-10 mb-4">Incidents <small aria-live="polite"> · {count} open</small></h2>
   <section>
   {!data.incidents.length&&<p>No incidents yet. Simulate a fault above to open one.</p>}
   {data.incidents.map(i=><article key={i.id} className="flex flex-wrap gap-4 py-3 items-center border-b border-slate-800">
    <small>INC-{String(i.id).padStart(3,'0')}</small><b>{i.service}</b>
    <p>{i.symptom==='errors'?'Requests failing':'High latency'} · {i.latency} ms</p><small>{new Date(i.opened*1000).toLocaleString()}</small>
    <span className={'ml-auto '+(i.resolved?'':'warn')}>{i.resolved?'Resolved':'Open'}</span>
   </article>)}
   </section>
   <Knowledge role={user.role}/>
   <Model/>
   <Logs/>
  </>}
 </main>
}
