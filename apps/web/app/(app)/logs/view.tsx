'use client'
import {useSearchParams} from 'next/navigation'
import {useEffect,useRef,useState} from 'react'
import {Legend,Point,Series,span,TimeChart} from '@/components/time-chart'
import {Button} from '@/components/ui/button'
import {Field,Input,Select} from '@/components/ui/field'
import {Code,Meta,PageTitle,Section,Text} from '@/components/ui/section'
import {Notice,Status,Tone} from '@/components/ui/status'
import {api,usePoll} from '@/lib/api'
import {periods,services} from '@/lib/services'
import {cn} from '@/lib/utils'

type Pattern={id:number,service:string,level:string,template:string,count:number,last_at:number}
type Log={seq:number,service:string,level:string,message:string,trace:string|null,pattern:number|null,
 attributes:Record<string,string|number|boolean|null>,at:number}
type Page={logs:Log[],next:number|null}
type Bars={step:number,points:{at:number,levels:Record<string,number>}[]}
const names=['service','level','contains','trace_id','pattern','minutes'] as const
type Filters=Record<typeof names[number],string>

const levels=['debug','info','warning','error','critical']
const tone=(level:string):Tone=>level==='warning'?'warning':level==='info'||level==='debug'?'neutral':'destructive'
const kinds:Series[]=[{key:'normal',label:'info and debug',fill:'fill-muted-foreground'},{key:'warning',label:'warning',fill:'fill-warning'},{key:'errors',label:'error and critical',fill:'fill-destructive'}]
const ALL='all'

/** The address holds the filters, so a search can be shared, bookmarked and reloaded. */
function fromAddress(given:{get:(name:string)=>string|null}){
 return Object.fromEntries(names.map(n=>[n,given.get(n)??(n==='minutes'?'60':'')])) as Filters
}
const query=(filters:Filters,skip:string[]=[])=>new URLSearchParams(names.filter(n=>filters[n]&&!skip.includes(n)).map(n=>[n,filters[n]]))

export function Explorer(){
 const address=useSearchParams()
 const [filters,setFilters]=useState(()=>fromAddress(address))
 const written=useRef(address.toString())
 // Waits for a pause in typing before searching.
 const [used,setUsed]=useState(filters)
 const [live,setLive]=useState(true)
 const [page,setPage]=useState<Page>()
 const [error,setError]=useState('')
 const [loading,setLoading]=useState(false)
 const {data:patterns}=usePoll<{patterns:Pattern[]}>('log-patterns?limit=100',15000)
 const timed=used.minutes!==ALL
 const {data:bars}=usePoll<Bars>('logs/histogram?'+(timed?query(used):'minutes=1440&'+query(used,['minutes'])))
 // A link to this page, such as the one in the menu, changes the filters while it is open.
 useEffect(()=>{
  if(address.toString()===written.current)return
  written.current=address.toString()
  setFilters(fromAddress(address))
 },[address])
 useEffect(()=>{
  const timer=setTimeout(()=>{
   setUsed(filters);setLive(true)
   // Writing an address that says the same could cancel a link that was just followed.
   const same=query(fromAddress(new URLSearchParams(written.current))).toString()
   if(query(filters).toString()===same)return
   written.current=query(filters).toString()
   history.replaceState(null,'','?'+written.current)
  },300)
  return ()=>clearTimeout(timer)
 },[filters])
 function search(before?:number){
  const wanted=query(used,['minutes'])
  wanted.set('limit','50')
  if(timed)wanted.set('since',String(Date.now()-Number(used.minutes)*60000))
  if(before)wanted.set('before',String(before))
  return api('logs?'+wanted) as Promise<Page>
 }
 useEffect(()=>{
  if(!live)return
  let active=true
  let timer:ReturnType<typeof setTimeout>
  async function poll(){
   try{const found=await search();if(active){setPage(found);setError('')}}
   catch(err){if(active)setError((err as Error).message)}
   if(active)timer=setTimeout(poll,3000)
  }
  poll()
  return ()=>{active=false;clearTimeout(timer)}
 },[used,live])
 async function older(){
  // New logs would move the list while someone reads further down.
  setLive(false);setLoading(true)
  try{const found=await search(page!.next!);setPage({logs:[...page!.logs,...found.logs],next:found.next});setError('')}
  catch(err){setError((err as Error).message)}
  finally{setLoading(false)}
 }
 const set=(change:Partial<Filters>)=>setFilters({...filters,...change})
 const narrowed=!!(filters.service||filters.level||filters.contains||filters.trace_id||filters.pattern)
 const none={service:'',level:'',contains:'',trace_id:'',pattern:''}
 const pattern=patterns?.patterns.find(p=>String(p.id)===filters.pattern)
 const points:Point[]|undefined=bars?.points.map(({at,levels:l})=>({at,normal:(l.info??0)+(l.debug??0),warning:l.warning??0,errors:(l.error??0)+(l.critical??0)}))
 return <>
  <PageTitle title="Logs">Everything your services reported. The newest 5000 logs are kept.</PageTitle>
  <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
   <Field label="Search messages"><Input value={filters.contains} maxLength={200} onChange={e=>set({contains:e.target.value})}/></Field>
   <Field label="Service"><Select value={filters.service} onChange={e=>set({service:e.target.value})}><option value="">All services</option>{services.map(s=><option key={s}>{s}</option>)}</Select></Field>
   <Field label="Level"><Select value={filters.level} onChange={e=>set({level:e.target.value})}><option value="">All levels</option>{levels.map(l=><option key={l}>{l}</option>)}</Select></Field>
   <Field label="Period"><Select value={filters.minutes} onChange={e=>set({minutes:e.target.value})}>{periods.map(([n,name])=><option key={n} value={n}>{name}</option>)}<option value={ALL}>All stored logs</option></Select></Field>
  </div>
  {narrowed&&<div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1">
   {filters.trace_id&&<Text>One request: <Code>{filters.trace_id}</Code></Text>}
   {filters.pattern&&<Text>Pattern: <Code>{pattern?`${pattern.service} · ${pattern.template}`:filters.pattern}</Code></Text>}
   <Button size="small" onClick={()=>set(none)}>Clear filters</Button></div>}
  {points&&bars&&<Section title="Logs over time" meta={timed?undefined:'last 24 hours'}><Legend series={kinds}/>
   <TimeChart label="Logs over time" kind="bars" points={points} step={bars.step} series={kinds} height={130}/>
   <details className="mt-2"><summary className="cursor-pointer text-meta text-muted-foreground">Show as a table</summary>
    <table className="mt-2 text-left text-sm tabular-nums"><thead><tr className="border-b">{['Time',...kinds.map(k=>k.label)].map(h=><th key={h} className="py-1 pr-6 font-medium text-muted-foreground">{h}</th>)}</tr></thead>
     <tbody>{points.filter(p=>kinds.some(k=>p[k.key])).map(p=><tr key={p.at} className="border-b"><td className="py-1 pr-6">{span(p.at,bars.step)}</td>{kinds.map(k=><td key={k.key}>{p[k.key]}</td>)}</tr>)}</tbody></table></details>
  </Section>}
  <Section title="Logs" meta={page&&`${page.logs.length}${page.next?' newest':''} shown`}>
   <div className="mb-3 flex flex-wrap items-center gap-3"><Button size="small" aria-pressed={live} onClick={()=>setLive(!live)}>{live?'Pause':'Continue live'}</Button>
    <Meta>{live?'New logs appear by themselves.':'Paused, so the list stays as it is.'}</Meta></div>
   {error&&<Notice className="mb-3">{error==='Invalid input'?'These filters are not valid. Clear them and try again.':'Logs unavailable. Retrying…'}</Notice>}
   {page&&!page.logs.length&&<div><Text>{narrowed||timed?'No logs match these filters.':'No logs yet. Services report here when they work.'}</Text>
    {timed&&<Button size="small" className="mt-3" onClick={()=>set({minutes:ALL})}>Search all stored logs</Button>}</div>}
   {page?.logs.map(log=><Entry key={log.seq} log={log} set={set}/>)}
   {page?.next&&<Button className="mt-4" disabled={loading} onClick={older}>{loading?'Loading…':'Show older logs'}</Button>}
  </Section>
  {patterns&&patterns.patterns.length>0&&<Section title="Patterns" meta={`${patterns.patterns.length} found`} description="Similar messages are grouped, and counted since the beginning. Select one to see its logs.">
   <div className="max-h-96 space-y-2 overflow-y-auto p-1">{patterns.patterns.map(p=>{
    const selected=filters.pattern===String(p.id)
    return <Button key={p.id} aria-pressed={selected} onClick={()=>set({pattern:selected?'':String(p.id)})}
     className={cn('w-full flex-wrap justify-start gap-x-4 gap-y-1 whitespace-normal text-left',selected&&'border-ring ring-1 ring-ring')}>
     <b>{p.count}×</b><Status tone={tone(p.level)}>{p.level}</Status><b>{p.service}</b><Code>{p.template}</Code>
     <Meta className="ml-auto">last seen {new Date(p.last_at).toLocaleString()}</Meta></Button>})}</div>
  </Section>}
 </>
}

function Entry({log,set}:{log:Log,set:(change:Partial<Filters>)=>void}){
 const duration=log.attributes.duration_ms
 return <details className="border-b py-2 last:border-b-0">
  <summary className="cursor-pointer"><span className="inline-flex w-[calc(100%-1.5rem)] flex-wrap items-center gap-x-4 gap-y-1 align-top">
   <Meta>{new Date(log.at).toLocaleTimeString()}</Meta><Status tone={tone(log.level)}>{log.level}</Status><b>{log.service}</b>
   <span className="min-w-0 break-words">{log.message}</span>{typeof duration==='number'&&<Meta className="ml-auto">{duration} ms</Meta>}</span></summary>
  <div className="space-y-3 py-3 pl-5">
   <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
    {[['time',new Date(log.at).toLocaleString()],...Object.entries(log.attributes),...(log.trace?[['trace',log.trace]]:[])].map(([k,v])=><div key={String(k)} className="contents">
     <dt className="text-muted-foreground">{k}</dt><dd className="font-mono text-meta [overflow-wrap:anywhere]">{String(v)}</dd></div>)}</dl>
   <div className="flex flex-wrap gap-2">
    {log.trace&&<Button size="small" onClick={()=>set({trace_id:log.trace!,service:'',level:'',contains:'',pattern:'',minutes:ALL})}>Logs of this request</Button>}
    {log.pattern&&<Button size="small" onClick={()=>set({pattern:String(log.pattern),trace_id:''})}>Similar logs</Button>}</div>
  </div>
 </details>
}
