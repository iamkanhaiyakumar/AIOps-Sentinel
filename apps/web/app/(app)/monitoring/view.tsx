'use client'
import Link from 'next/link'
import {useEffect,useState} from 'react'
import {Legend,Point,roundTop,Series,span,TimeChart} from '@/components/time-chart'
import {Button} from '@/components/ui/button'
import {Field,Select} from '@/components/ui/field'
import {Card,Meta,PageTitle,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'
import {api,usePoll} from '@/lib/api'
import {periods,services,State,states} from '@/lib/services'
import {useUser} from '../../access'

type Numbers={count:number,failed:number,slow:number,p50:number|null,p95:number|null}
type Service=Numbers&{name:string,state:State,points:(Numbers&{at:number})[]}
type Report={start:number,step:number,threshold:number,complete:boolean,services:Service[]}

const PAUSE=5000
const speed:Series[]=[{key:'p95',label:'95% were faster',fill:'fill-primary',stroke:'stroke-primary'}]
const outcomes:Series[]=[{key:'fine',label:'in time',fill:'fill-success'},{key:'slow',label:'slow',fill:'fill-warning'},{key:'failed',label:'failed',fill:'fill-destructive'}]

export function Monitoring(){
 const user=useUser()
 const [minutes,setMinutes]=useState(15)
 const [checking,setChecking]=useState(false)
 const [problem,setProblem]=useState('')
 const {data,error}=usePoll<Report>('metrics?minutes='+minutes,3000)
 const may=user.role!=='viewer'
 useEffect(()=>{
  if(!checking||!may)return
  let active=true
  let timer:ReturnType<typeof setTimeout>
  async function round(){
   // A page in the background should not keep the services busy.
   if(!document.hidden){
    const answers=await Promise.allSettled(services.map(name=>api('checks/'+name,'POST')))
    const failed=answers.find(a=>a.status==='rejected')
    if(active)setProblem(failed?(failed.reason as Error).message:'')
   }
   if(active)timer=setTimeout(round,PAUSE)
  }
  round()
  return ()=>{active=false;clearTimeout(timer)}
 },[checking,may])
 // One scale for all services, so that their lines can be compared.
 const top=data&&roundTop(Math.max(data.threshold,...data.services.flatMap(s=>s.points.map(p=>p.p95??0))))
 return <>
  <PageTitle title="Live monitoring">How fast each service works and how often it fails, calculated from the logs of your workspace.</PageTitle>
  <div className="mt-6 flex flex-wrap items-end gap-4">
   <Field label="Period"><Select value={minutes} onChange={e=>setMinutes(Number(e.target.value))}>{periods.map(([n,name])=><option key={n} value={n}>{name}</option>)}</Select></Field>
   {may&&<Button variant={checking?'secondary':'primary'} onClick={()=>{setChecking(!checking);setProblem('')}}>{checking?'Stop live checks':'Start live checks'}</Button>}
   <Meta role="status" className="py-2.5">{checking?'Each service does one piece of work every 5 seconds, while this page is open.':may&&'Live checks give the services work to measure.'}</Meta>
  </div>
  {error&&<Notice className="mt-4">Metrics unavailable. Data may be stale. Retrying…</Notice>}
  {problem&&<Notice className="mt-4">{problem}. No measurement was recorded.</Notice>}
  {data&&!data.complete&&<Notice tone="warning" className="mt-4">The oldest logs of this period were already removed, so earlier numbers are too low.</Notice>}
  {data?.services.every(s=>!s.count)&&<Text className="mt-6">No work was logged in this period.{may&&' Start live checks, or simulate a fault on the overview.'}</Text>}
  <div className="mt-6 space-y-6">{data?.services.map(s=>{
   const points:Point[]=s.points.map(p=>({at:p.at,p95:p.p95,fine:p.count-p.failed-p.slow,slow:p.slow,failed:p.failed}))
   const [tone,word]=states[s.state]
   return <Card key={s.name} role="region" aria-label={s.name}>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1"><h2 className="text-xl font-semibold">{s.name}</h2><Status tone={tone}>{word}</Status>
     <Link href={'/logs?service='+s.name} className="ml-auto text-sm underline">Logs of {s.name}</Link></div>
    <dl className="my-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
     {[['Work done',s.count],['Failed',s.failed],['Typical time',s.p50===null?'–':s.p50.toLocaleString()+' ms'],['95% faster than',s.p95===null?'–':s.p95.toLocaleString()+' ms']]
      .map(([name,value])=><div key={name}><dt className="text-meta text-muted-foreground">{name}</dt><dd className="text-2xl font-semibold">{value}</dd></div>)}</dl>
    {s.count>0&&<><div className="grid grid-cols-1 gap-6 md:grid-cols-2">
     <div><h3 className="mb-1 text-sm font-semibold">Time per piece of work, ms</h3><p className="text-meta text-muted-foreground">95% were faster than the line</p>
      <TimeChart label={`Time per piece of work of ${s.name}`} kind="line" points={points} step={data.step} series={speed} unit="ms" limit={data.threshold} top={top}/></div>
     <div><h3 className="mb-1 text-sm font-semibold">Pieces of work</h3><Legend series={outcomes}/>
      <TimeChart label={`Pieces of work of ${s.name}`} kind="bars" points={points} step={data.step} series={outcomes}/></div>
    </div>
    <details className="mt-3"><summary className="cursor-pointer text-meta text-muted-foreground">Show as a table</summary>
     <div className="overflow-x-auto"><table className="mt-2 w-full text-left text-sm tabular-nums"><thead><tr className="border-b">{['Time','Work done','Slow','Failed','Typical, ms','95% faster than, ms'].map(h=><th key={h} className="py-1 pr-4 font-medium text-muted-foreground">{h}</th>)}</tr></thead>
      <tbody>{s.points.filter(p=>p.count).map(p=><tr key={p.at} className="border-b"><td className="whitespace-nowrap py-1 pr-4">{span(p.at,data.step)}</td><td>{p.count}</td><td>{p.slow}</td><td>{p.failed}</td><td>{p.p50}</td><td>{p.p95}</td></tr>)}</tbody></table></div></details></>}
   </Card>
  })}</div>
 </>
}
