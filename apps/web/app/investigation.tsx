'use client'
import {useEffect,useState} from 'react'
import {Button} from '@/components/ui/button'
import {Meta,Text} from '@/components/ui/section'
import {Notice,Status,Tone} from '@/components/ui/status'
import {Proposal,Remediation} from './remediation'

type Log={seq:number,service:string,level:string,message:string,at:number}
type Source={document:number,title:string,version:number,heading:string,page:number|null}
type Root={statement:string,confidence:'high'|'medium'|'low'|'none',support:string[],against:string[]}
type Report={root?:Root|null,remediation:Proposal|null,at:number,requested_by:string,logs_until:number,duration_ms:number,
 findings:{check:string,text:string,logs:Log[]}[],advice:{text:string,source:Source}[],
 steps:{agent:string,action:string}[]}
const checks:Record<string,string>={problem:'The problem',errors:'Errors',time:'Where the time went',
 trace:'The same request',others:'Other services'}
const trust:Record<Root['confidence'],Tone>={high:'success',medium:'warning',low:'destructive',none:'neutral'}
const place=(s:Source)=>`${s.title}${s.heading?' · '+s.heading:''}${s.page?`, page ${s.page}`:''}`

export function Investigation({alert,until,manage}:{alert:number,until:number,manage:boolean}){
 const [report,setReport]=useState<Report|null>()
 const [busy,setBusy]=useState(false)
 const [notice,setNotice]=useState('')
 const url=`/api/alerts/${alert}/investigation`
 useEffect(()=>{
  let active=true
  fetch(url,{cache:'no-store'}).then(async res=>{
   if(!res.ok&&res.status!==404)throw Error()
   const body=res.ok?await res.json():null
   if(active)setReport(body)
  }).catch(()=>{if(active){setNotice('The report could not be loaded.');setReport(null)}})
  return ()=>{active=false}
 },[url])
 async function start(){
  setBusy(true);setNotice('')
  try{
   const res=await fetch(url,{method:'POST',headers:{'X-Sentinel':'1'}})
   if(!res.ok)throw Error()
   setReport(await res.json())
  }catch{setNotice('The investigation failed. Try again.')}
  setBusy(false)
 }
 return <div className="min-w-0 basis-full space-y-5 border-l-2 pl-4" aria-label="Investigation report">
  {notice&&<Notice>{notice}</Notice>}
  {report===undefined&&<Text>Loading…</Text>}
  {report===null&&<Text>Not investigated yet.{!manage&&' An operator can start it.'}</Text>}
  {report&&<>
   {report.root&&<div>
    <h3 className="font-semibold">{report.root.statement}</h3>
    {report.root.confidence!=='none'&&<Status tone={trust[report.root.confidence]}>Confidence: {report.root.confidence}</Status>}
    <Reasons title="What supports this" lines={report.root.support}/>
    <Reasons title="What speaks against it" lines={report.root.against}/></div>}
   {report.remediation&&<Remediation proposal={report.remediation} manage={manage} onChange={remediation=>setReport({...report,remediation})}/>}
   <div>
    <h3 className="font-semibold">What the logs show</h3>
    {report.findings.map(f=><div key={f.check} className="mt-3"><Meta>{checks[f.check]??f.check}</Meta>
     <Text className="text-foreground">{f.text}</Text>
     {f.logs.length>0&&<details><summary className="cursor-pointer text-meta text-muted-foreground">{f.logs.length===1?'An example':`${f.logs.length} examples`}</summary>
      {f.logs.map(l=><Text key={l.seq}><Meta>{new Date(l.at).toLocaleTimeString()} · {l.service} · {l.level}</Meta> {l.message}</Text>)}</details>}
    </div>)}
   </div>
   <div>
    <h3 className="font-semibold">What your documents say</h3>
    {!report.advice.length&&<Text className="mt-3">Nothing fitting was found. Add a runbook for this cause to the knowledge base.</Text>}
    {report.advice.map((a,i)=><p key={i} className="mt-3 break-words">“{a.text}” <Meta>{place(a.source)}</Meta></p>)}
   </div>
   <Meta className="block">{new Date(report.at).toLocaleString()} · started by {report.requested_by} · {report.steps.length} steps in {(report.duration_ms/1000).toFixed(1)} s. The agents change nothing without an approval.</Meta>
   {until>report.logs_until&&<Notice tone="warning">There are newer logs for this alert.</Notice>}
  </>}
  {manage&&report!==undefined&&<Button size="small" disabled={busy} onClick={start}>{busy?'Investigating…':report?'Investigate again':'Start investigation'}</Button>}
 </div>
}

function Reasons({title,lines}:{title:string,lines:string[]}){
 if(!lines.length)return null
 return <div className="mt-2"><Meta>{title}</Meta><ul className="list-disc pl-5">{lines.map(l=><li key={l}>{l}</li>)}</ul></div>
}
