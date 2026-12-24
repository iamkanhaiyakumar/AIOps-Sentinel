'use client'
import {useEffect,useRef,useState} from 'react'

type Alert={id:number,service:string,symptom:'errors'|'latency',cause:string|null,reason:string,
 observed_cause:string|null,observed_confidence:number|null,count:number,first_at:number,last_at:number,
 acknowledged:number|null,acknowledged_by:string|null,resolved:number|null,resolved_by:string|null}
const causes:Record<string,string>={latency:'Slow responses',cpu:'High CPU',memory:'High memory',
 database:'Slow database',connection:'Connection failure',error:'Application error',unknown:'Unknown'}
const named=(cause:string|null)=>causes[cause??'unknown']??cause

export function Alerts({manage}:{manage:boolean}){
 const [alerts,setAlerts]=useState<Alert[]>()
 const [error,setError]=useState(false)
 const [notice,setNotice]=useState('')
 const [busy,setBusy]=useState(false)
 const version=useRef(0)
 async function load(){
  const id=++version.current
  try{
   const res=await fetch('/api/alerts?limit=10',{cache:'no-store'})
   if(!res.ok)throw Error()
   const {alerts}=await res.json()
   if(id===version.current){setAlerts(alerts);setError(false)}
  }catch{if(id===version.current)setError(true)}
 }
 async function act(alert:Alert,action:'acknowledge'|'resolve'){
  setBusy(true);setNotice('')
  try{
   const res=await fetch(`/api/alerts/${alert.id}/${action}`,{method:'POST',headers:{'X-Sentinel':'1'}})
   if(res.status===404)setNotice('This alert is already closed.')
   else if(!res.ok)throw Error()
  }catch{setNotice('The alert could not be changed. Try again.')}
  await load()
  setBusy(false)
 }
 useEffect(()=>{
  load()
  const timer=setInterval(load,3000)
  return ()=>{clearInterval(timer);version.current++}
 },[])
 const open=alerts?.filter(a=>!a.resolved).length??0
 return <>
  <h2 className="text-xl font-semibold mt-10 mb-4">Live alerts <small aria-live="polite"> · {open} open</small></h2>
  <section aria-label="Live alerts">
   <p className="mb-3">Found in the logs of your services. An alert closes when the service works normally again.</p>
   {error&&<p role="alert" className="warn">Alerts unavailable. Retrying…</p>}
   {notice&&<p role="alert" className="warn">{notice}</p>}
   {alerts&&!alerts.length&&<p>No alerts yet.</p>}
   {alerts?.map(a=><article key={a.id} className="flex flex-wrap gap-x-4 gap-y-2 py-3 items-center border-b border-slate-800">
    <small>{new Date(a.first_at).toLocaleTimeString()}</small><b>{a.service}</b>
    <span className={a.resolved?'':'warn'}>{a.symptom==='errors'?'Requests failing':'Slow work'}</span>
    <p>Likely cause: {named(a.cause)}</p>
    <small>{a.reason} · {a.count} {a.count===1?'log':'logs'}</small>
    {a.observed_cause&&<small title="For observation only. It does not decide anything.">Model says: {named(a.observed_cause)} ({Math.round((a.observed_confidence??0)*100)}%)</small>}
    <span className={'ml-auto '+(a.resolved?'':'warn')}>{a.resolved?(a.resolved_by?'Closed by '+a.resolved_by:'Recovered')
     :a.acknowledged_by?'Seen by '+a.acknowledged_by:'Open'}</span>
    {manage&&!a.resolved&&<div className="flex gap-2">
     {!a.acknowledged&&<button className="w-auto" disabled={busy} aria-label={`Acknowledge alert for ${a.service}`} onClick={()=>act(a,'acknowledge')}>Acknowledge</button>}
     <button className="w-auto" disabled={busy} aria-label={`Close alert for ${a.service}`} onClick={()=>act(a,'resolve')}>Close</button></div>}
   </article>)}
  </section>
 </>
}
