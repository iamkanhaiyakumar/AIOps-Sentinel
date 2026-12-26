'use client'
import Link from 'next/link'
import {useState} from 'react'
import {Field,Select} from '@/components/ui/field'
import {Meta,PageTitle,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'
import {usePoll} from '@/lib/api'
import {periods,State,states} from '@/lib/services'
import {cn} from '@/lib/utils'

type Node={name:string,state:State,count:number,failed:number,p50:number|null}
type Edge={source:string,target:string,count:number,median_ms:number|null,state:State}
type Found={services:Node[],edges:Edge[],shared:{services:string[],count:number}[]}

const words=(e:Edge)=>e.median_ms===null?`refused ${e.count} ${e.count===1?'time':'times'}`:`${e.count} × about ${e.median_ms.toLocaleString()} ms`
const outline:Record<State,string>={healthy:'stroke-success',problem:'stroke-destructive',unknown:'stroke-input'}

export function ServiceMap(){
 const [minutes,setMinutes]=useState(60)
 const {data,error}=usePoll<Found>('service-map?minutes='+minutes)
 return <>
  <PageTitle title="Service map">What each service was seen to depend on. Only what the logs show, so a connection nobody used is missing.</PageTitle>
  <Field label="Period" className="mt-6 max-w-60"><Select value={minutes} onChange={e=>setMinutes(Number(e.target.value))}>{periods.map(([n,name])=><option key={n} value={n}>{name}</option>)}</Select></Field>
  {error&&<Notice className="mt-4">Service map unavailable. Data may be stale. Retrying…</Notice>}
  {data&&<>
   <Section title="Map" className="hidden sm:block"><Drawing {...data}/></Section>
   <Section title="Connections" meta={`${data.edges.length} seen`}>
    {!data.edges.length&&<Text>No connection was seen in this period.</Text>}
    {data.edges.map(e=><Row key={e.source+e.target}><b>{e.source}</b><span aria-hidden>→</span><b>{e.target}</b><Meta>{words(e)}</Meta>
     <Status className="ml-auto" tone={states[e.state][0]}>{e.state==='problem'?(e.median_ms===null?'Refused':'Slow'):'Healthy'}</Status></Row>)}
    {data.shared.map(s=><Row key={s.services.join()}><b>{s.services.join(' and ')}</b><Text>worked on {s.count} {s.count===1?'request':'requests'} together</Text></Row>)}
   </Section>
   <Section title="Services">{data.services.map(s=><Row key={s.name}><b>{s.name}</b><Meta>{s.count} × work{s.failed>0&&`, ${s.failed} failed`}{s.p50!==null&&`, typically ${s.p50.toLocaleString()} ms`}</Meta>
    <Link href={'/logs?service='+s.name} className="text-sm underline">Logs of {s.name}</Link>
    <Status className="ml-auto" tone={states[s.state][0]}>{states[s.state][1]}</Status></Row>)}</Section>
  </>}
 </>
}

const WIDE=210,TALL=64,GAP=36
function Drawing({services,edges}:Found){
 const targets=[...new Set(edges.map(e=>e.target))]
 const height=services.length*(TALL+GAP)
 const left=(i:number)=>GAP/2+i*(TALL+GAP)
 const right=(i:number)=>height/(targets.length+1)*(i+1)-TALL/2
 return <svg viewBox={`0 0 760 ${height}`} className="mx-auto block w-full max-w-3xl" aria-hidden>
  {edges.map(e=>{
   const from=left(services.findIndex(s=>s.name===e.source))+TALL/2,to=right(targets.indexOf(e.target))+TALL/2
   // The label sits near the service, where the lines are still apart.
   const x=WIDE+100,share=100/(760-2*WIDE)
   return <g key={e.source+e.target}><path d={`M${WIDE} ${from}L${760-WIDE} ${to}`} strokeWidth="2" strokeDasharray={e.state==='problem'?'7 5':undefined} className={outline[e.state]}/>
    <text x={x} y={from+(to-from)*share-7} textAnchor="middle" strokeWidth="5" paintOrder="stroke" className="fill-foreground stroke-card text-[12px]">{words(e)}</text></g>
  })}
  {services.map((s,i)=><Box key={s.name} x={1} y={left(i)} name={s.name} state={s.state} detail={states[s.state][1]}/>)}
  {targets.map((name,i)=>{
   const bad=edges.some(e=>e.target===name&&e.state==='problem')
   return <Box key={name} x={760-WIDE-1} y={right(i)} name={name} state={bad?'problem':'healthy'} detail={bad?'Problem for a service':'As usual'}/>
  })}
 </svg>
}
const Box=({x,y,name,state,detail}:{x:number,y:number,name:string,state:State,detail:string})=><g>
 <rect x={x} y={y} width={WIDE} height={TALL} rx="8" strokeWidth="2" className={cn('fill-background',outline[state])}/>
 <text x={x+16} y={y+27} className="fill-foreground text-[15px] font-semibold">{name}</text><text x={x+16} y={y+47} className="fill-muted-foreground text-[12px]">{detail}</text></g>
