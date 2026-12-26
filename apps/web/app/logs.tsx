'use client'
import {useEffect,useState} from 'react'
import {Button} from '@/components/ui/button'
import {Field,Input,Select} from '@/components/ui/field'
import {Code,Meta,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status,Tone} from '@/components/ui/status'
import {cn} from '@/lib/utils'

const services=['Payments','Authentication','Users']
const levels=['info','warning','error']
const tone=(level:string):Tone=>level==='warning'?'warning':level==='info'||level==='debug'?'neutral':'destructive'

type Pattern={id:number,service:string,level:string,template:string,count:number,last_at:number}
type Log={seq:number,service:string,level:string,message:string,trace:string|null,
 attributes:Record<string,string|number|boolean|null>,at:number}

export function Logs(){
 const [service,setService]=useState('')
 const [level,setLevel]=useState('')
 const [contains,setContains]=useState('')
 const [pattern,setPattern]=useState<Pattern>()
 const [patterns,setPatterns]=useState<Pattern[]>([])
 const [rows,setRows]=useState<Log[]>()
 const [error,setError]=useState(false)
 useEffect(()=>{
  let active=true
  let timer:ReturnType<typeof setTimeout>
  const query=new URLSearchParams({limit:'20'})
  if(service)query.set('service',service)
  if(level)query.set('level',level)
  if(contains)query.set('contains',contains)
  if(pattern)query.set('pattern',String(pattern.id))
  async function poll(){
   try{
    const answers=await Promise.all(['/api/logs?'+query,'/api/log-patterns?limit=8']
     .map(url=>fetch(url,{cache:'no-store'})))
    if(answers.some(res=>!res.ok))throw Error()
    const [{logs},{patterns}]=await Promise.all(answers.map(res=>res.json()))
    if(active){setRows(logs);setPatterns(patterns);setError(false)}
   }catch{if(active)setError(true)}
   if(active)timer=setTimeout(poll,5000)
  }
  // Waits for a pause in typing before searching.
  timer=setTimeout(poll,300)
  return ()=>{active=false;clearTimeout(timer)}
 },[service,level,contains,pattern])
 const filtered=!!(service||level||contains||pattern)
 return <>
  {patterns.length>0&&<Section title="Log patterns" description="Similar messages are grouped. Select a pattern to see its logs.">
   <div className="space-y-2">{patterns.map(p=><Button key={p.id} aria-pressed={pattern?.id===p.id}
    onClick={()=>setPattern(pattern?.id===p.id?undefined:p)}
    className={cn('w-full flex-wrap justify-start gap-x-4 gap-y-1 whitespace-normal text-left',pattern?.id===p.id&&'border-ring ring-1 ring-ring')}>
    <b>{p.count}×</b><Status tone={tone(p.level)}>{p.level}</Status>
    <b>{p.service}</b><Code>{p.template}</Code>
    <Meta className="ml-auto">last seen {new Date(p.last_at).toLocaleTimeString()}</Meta>
   </Button>)}</div>
  </Section>}
  <Section id="logs" title="Recent logs">
   <div className="mb-4 grid gap-4 sm:grid-cols-3">
    <Field label="Service"><Select value={service} onChange={e=>setService(e.target.value)}>
     <option value="">All services</option>{services.map(s=><option key={s}>{s}</option>)}</Select></Field>
    <Field label="Level"><Select value={level} onChange={e=>setLevel(e.target.value)}>
     <option value="">All levels</option>{levels.map(l=><option key={l} value={l}>{l[0].toUpperCase()+l.slice(1)}</option>)}</Select></Field>
    <Field label="Search messages"><Input value={contains} maxLength={200} onChange={e=>setContains(e.target.value)}/></Field>
   </div>
   {pattern&&<Text className="mb-3">Pattern: <Code>{pattern.template}</Code>{' '}
    <Button variant="ghost" size="small" onClick={()=>setPattern(undefined)}>Show all logs</Button></Text>}
   {error&&<Notice className="mb-3">Logs unavailable. Retrying…</Notice>}
   {rows&&!rows.length&&<Text>{filtered?'No logs match these filters.':'No logs yet. Demo services send logs here when you simulate or restore a fault.'}</Text>}
   {rows?.map(r=><Row key={r.seq} className="gap-y-1 py-2">
    <Meta>{new Date(r.at).toLocaleTimeString()}</Meta>
    <Status tone={tone(r.level)}>{r.level}</Status>
    <b>{r.service}</b><Text>{r.message}</Text>
    <Meta className="[overflow-wrap:anywhere]">{Object.entries(r.attributes).map(([k,v])=>`${k}=${v}`).join(' ')}</Meta>
    {r.trace&&<Meta className="ml-auto" title={r.trace}>trace {r.trace.slice(0,8)}</Meta>}
   </Row>)}
  </Section>
 </>
}
