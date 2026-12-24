'use client'
import {useEffect,useState} from 'react'

const services=['Payments','Authentication','Users']
const levels=['info','warning','error']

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
  {patterns.length>0&&<>
   <h2 className="text-xl font-semibold mt-10 mb-4">Log patterns</h2>
   <section>
    <p className="mb-3">Similar messages are grouped. Select a pattern to see its logs.</p>
    {patterns.map(p=><button key={p.id} type="button" aria-pressed={pattern?.id===p.id}
     onClick={()=>setPattern(pattern?.id===p.id?undefined:p)}
     className={`pattern ${pattern?.id===p.id?'selected':''}`}>
     <b>{p.count}×</b>
     <span className={p.level==='info'||p.level==='debug'?'':'warn'}>{p.level}</span>
     <b>{p.service}</b><code>{p.template}</code>
     <small className="ml-auto">last seen {new Date(p.last_at).toLocaleTimeString()}</small>
    </button>)}
   </section>
  </>}
  <h2 className="text-xl font-semibold mt-10 mb-4">Recent logs</h2>
  <section>
   <div className="grid sm:grid-cols-3 gap-4 mb-4">
    <label>Service<select value={service} onChange={e=>setService(e.target.value)}>
     <option value="">All services</option>{services.map(s=><option key={s}>{s}</option>)}</select></label>
    <label>Level<select value={level} onChange={e=>setLevel(e.target.value)}>
     <option value="">All levels</option>{levels.map(l=><option key={l} value={l}>{l[0].toUpperCase()+l.slice(1)}</option>)}</select></label>
    <label>Search messages<input value={contains} maxLength={200} onChange={e=>setContains(e.target.value)}/></label>
   </div>
   {pattern&&<p className="mb-3">Pattern: <code>{pattern.template}</code>{' '}
    <button type="button" className="link" onClick={()=>setPattern(undefined)}>Show all logs</button></p>}
   {error&&<p role="alert" className="warn">Logs unavailable. Retrying…</p>}
   {rows&&!rows.length&&<p>{filtered?'No logs match these filters.':'No logs yet. Demo services send logs here when you simulate or restore a fault.'}</p>}
   {rows?.map(r=><div key={r.seq} className="flex flex-wrap gap-x-4 gap-y-1 py-2 items-center border-b border-slate-800">
    <small>{new Date(r.at).toLocaleTimeString()}</small>
    <span className={r.level==='info'||r.level==='debug'?'':'warn'}>{r.level}</span>
    <b>{r.service}</b><p>{r.message}</p>
    <small>{Object.entries(r.attributes).map(([k,v])=>`${k}=${v}`).join(' ')}</small>
    {r.trace&&<small className="ml-auto" title={r.trace}>trace {r.trace.slice(0,8)}</small>}
   </div>)}
  </section>
 </>
}
