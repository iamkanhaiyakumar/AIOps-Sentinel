'use client'
import {useState,useEffect,useRef} from 'react'

import {Button} from '@/components/ui/button'
import {Field,Select} from '@/components/ui/field'
import {Card,Meta,PageTitle,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'
import {cn} from '@/lib/utils'
import {Members,useUser} from './access'
import {Alerts} from './alerts'
import {Knowledge} from './knowledge'
import {Model} from './model'

type Service={name:string,latency:number,fault:boolean}
type Snapshot={threshold:number,source:'measured'|'simulated',services:Service[],incidents:{
 id:number,service:string,symptom:'latency'|'errors',latency:number,opened:number,resolved:number|null
}[]}
const faults=[['latency','Slow responses'],['cpu','High CPU'],['memory','High memory'],
 ['database','Slow database'],['connection','Connection failure'],['error','Application error']]
const sections=[['alerts','Alerts'],['incidents','Incidents'],['knowledge','Knowledge base'],['model','Model']]

export function Dashboard(){
 const user=useUser()
 const [data,setData]=useState<Snapshot>()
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
 return <>
  <PageTitle title="Service overview"/>
  <nav aria-label="On this page" className="mt-3 flex flex-wrap gap-x-5 text-sm">{sections.map(([id,name])=><a key={id} href={'#'+id} className="py-1 underline">{name}</a>)}</nav>
  {error&&<Notice className="mt-4">API unavailable. Data may be stale. Retrying…</Notice>}
  {notice&&<Notice className="mt-4">{notice}</Notice>}
  {!data&&!error&&<Text className="mt-3">Connecting…</Text>}
  {data&&<>
   <Text className="mb-6 mt-3">{data.source==='measured'?'Latency measured from demo services':'Simulated latency'} · Alert at {data.threshold} ms · Refreshes every 5 seconds</Text>
   <div className="grid gap-4 sm:grid-cols-3">
    {data.services.map(s=><Card key={s.name} className="flex flex-col">
     <div className="flex flex-wrap justify-between gap-2"><b>{s.name}</b><Status tone={s.fault?'destructive':'success'}>{s.fault?'Degraded':'Healthy'}</Status></div>
     <div className="my-5 text-4xl tabular-nums">{s.latency} <Meta>ms</Meta></div>
     <div className="mb-5 h-1.5 rounded bg-muted" aria-hidden><div className={cn('h-full rounded',s.fault?'bg-destructive':'bg-success')} style={{width:Math.min(100,s.latency/data.threshold*100)+'%'}}/></div>
     {user.role!=='viewer'&&<div className="mt-auto space-y-3">
      {!s.fault&&<Field label="Fault"><Select aria-label={'Fault for '+s.name} disabled={busy||error}
       value={chosen[s.name]??'latency'} onChange={e=>setChosen({...chosen,[s.name]:e.target.value})}>
       {faults.map(([kind,label])=><option key={kind} value={kind}>{label}</option>)}</Select></Field>}
      <Button className="w-full" disabled={busy||error} onClick={()=>sync(s)}>{s.fault?'Restore service':'Simulate fault'}</Button>
     </div>}
    </Card>)}
   </div>
   <Alerts manage={user.role!=='viewer'}/>
   <Section id="incidents" title="Incidents" meta={`${count} open`}>
    {!data.incidents.length&&<Text>No incidents yet. Simulate a fault above to open one.</Text>}
    {data.incidents.map(i=><Row key={i.id}>
     <Meta>INC-{String(i.id).padStart(3,'0')}</Meta><b>{i.service}</b>
     <Text>{i.symptom==='errors'?'Requests failing':'High latency'} · {i.latency} ms</Text><Meta>{new Date(i.opened*1000).toLocaleString()}</Meta>
     <Status className="ml-auto" tone={i.resolved?'success':'destructive'}>{i.resolved?'Resolved':'Open'}</Status>
    </Row>)}
   </Section>
   <Knowledge role={user.role}/>
   <Model/>
  </>}
  {user.role==='admin'&&<Members/>}
 </>
}
