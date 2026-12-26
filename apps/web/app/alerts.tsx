'use client'
import Link from 'next/link'
import {useEffect,useRef,useState} from 'react'
import {Button} from '@/components/ui/button'
import {Meta,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'
import {Investigation} from './investigation'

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
 const [shown,setShown]=useState<number>()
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
 return <Section id="alerts" title="Live alerts" meta={`${open} open`}
  description="Found in the logs of your services. An alert closes when the service works normally again.">
  {error&&<Notice className="mb-3">Alerts unavailable. Retrying…</Notice>}
  {notice&&<Notice className="mb-3">{notice}</Notice>}
  {alerts&&!alerts.length&&<Text>No alerts yet.</Text>}
  {alerts?.map(a=><Row key={a.id}>
   <Meta>{new Date(a.first_at).toLocaleTimeString()}</Meta><b>{a.service}</b>
   <span>{a.symptom==='errors'?'Requests failing':'Slow work'}</span>
   <Text>Likely cause: {named(a.cause)}</Text>
   <Meta>{a.reason} · {a.count} {a.count===1?'log':'logs'}</Meta>
   {a.observed_cause&&<Meta title="For observation only. It does not decide anything.">Model says: {named(a.observed_cause)} ({Math.round((a.observed_confidence??0)*100)}%)</Meta>}
   <Status className="ml-auto" tone={a.resolved?'success':a.acknowledged_by?'warning':'destructive'}>{a.resolved?(a.resolved_by?'Closed by '+a.resolved_by:'Recovered')
    :a.acknowledged_by?'Seen by '+a.acknowledged_by:'Open'}</Status>
   <div className="flex basis-full flex-wrap gap-2">
    <Button asChild size="small"><Link href={'/logs?service='+a.service} aria-label={`Logs of ${a.service}`}>Logs</Link></Button>
    <Button size="small" aria-expanded={shown===a.id} aria-label={`Investigation of ${a.service}`} onClick={()=>setShown(shown===a.id?undefined:a.id)}>Investigation</Button>
    {manage&&!a.resolved&&<>{!a.acknowledged&&<Button size="small" disabled={busy} aria-label={`Acknowledge alert for ${a.service}`} onClick={()=>act(a,'acknowledge')}>Acknowledge</Button>}
     <Button size="small" disabled={busy} aria-label={`Close alert for ${a.service}`} onClick={()=>act(a,'resolve')}>Close</Button></>}</div>
   {shown===a.id&&<Investigation alert={a.id} until={a.last_at} manage={manage}/>}
  </Row>)}
 </Section>
}
