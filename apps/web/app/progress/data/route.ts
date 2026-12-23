import {execFile} from 'node:child_process'
import {open,readFile,readdir} from 'node:fs/promises'
import path from 'node:path'
import {promisify} from 'node:util'
import type {Change,Progress,Step,Task} from '../types'

export const dynamic='force-dynamic'

const root=path.resolve(process.cwd(),'../..')
const run=promisify(execFile)
const api=process.env.SENTINEL_API_URL||'http://127.0.0.1:8765'
const targets=[
 ['API and database',api+'/health/ready'],
 ['Payments','http://127.0.0.1:8771/health/live'],
 ['Authentication','http://127.0.0.1:8772/health/live'],
 ['Users','http://127.0.0.1:8773/health/live'],
]
const TAIL=4*1024*1024

async function git(...args:string[]){
 try{return (await run('git',args,{cwd:root,timeout:4000,windowsHide:true})).stdout.trimEnd()}
 catch{return ''}
}

async function tasks():Promise<Task[]>{
 const text=await readFile(path.join(root,'TASKS.md'),'utf8').catch(()=>'')
 let group=''
 return text.split(/\r?\n/).flatMap(line=>{
  if(line.startsWith('## '))group=line.slice(3)
  const match=/^- \[([ x])\] (\d+)\. (.+)$/.exec(line)
  return match?[{id:Number(match[2]),name:match[3],done:match[1]==='x',group}]:[]
 })
}

async function work():Promise<Progress['work']>{
 try{
  const raw=JSON.parse(await readFile(path.join(root,'.local-status.json'),'utf8'))
  if(typeof raw.title!=='string'||!Array.isArray(raw.steps))return null
  const steps:Step[]=raw.steps.map((s:Partial<Step>)=>({text:String(s.text),
   state:s.state==='done'||s.state==='active'?s.state:'pending'}))
  return {title:raw.title,updated:String(raw.updated??''),steps}
 }catch{return null}
}

async function services(){
 return Promise.all(targets.map(async([name,url])=>{
  const started=performance.now()
  const up=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(2000)}).then(r=>r.ok,()=>false)
  return {name,up,ms:Math.round(performance.now()-started)}
 }))
}

type Span={name:string,context:{trace_id:string},start_time:string,end_time:string,
 status:{status_code:string},attributes:Record<string,unknown>,resource:{attributes:Record<string,unknown>}}

async function tail(file:string){
 const handle=await open(file)
 try{
  const {size}=await handle.stat()
  const start=Math.max(0,size-TAIL)
  const buffer=Buffer.alloc(size-start)
  await handle.read(buffer,0,buffer.length,start)
  return buffer.toString('utf8').split('\n')
 }finally{await handle.close()}
}

async function changes():Promise<Change[]>{
 const folder=path.join(root,'traces')
 const files=(await readdir(folder).catch(()=>[] as string[])).filter(f=>f.endsWith('.jsonl'))
 const lines=(await Promise.all(files.map(f=>tail(path.join(folder,f)).catch(()=>[] as string[])))).flat()
 const spans=lines.flatMap(line=>{
  if(!/"name": "(simulation\.change|PUT \/fault|GET \/work)"/.test(line))return []
  // The first or last line can be cut off.
  try{return [JSON.parse(line) as Span]}catch{return []}
 })
 const time=(s:Span)=>Date.parse(s.end_time)-Date.parse(s.start_time)
 return spans.filter(s=>s.name==='simulation.change')
  .sort((a,b)=>b.start_time.localeCompare(a.start_time)).slice(0,8)
  .map(s=>({id:s.context.trace_id,at:s.start_time,service:String(s.attributes['sentinel.service']),
   fault:s.attributes['sentinel.fault']===true,failed:s.status.status_code==='ERROR',
   latency:Number(s.attributes['sentinel.latency_ms']??0),
   calls:spans.filter(c=>c!==s&&c.context.trace_id===s.context.trace_id)
    .sort((a,b)=>a.start_time.localeCompare(b.start_time))
    .map(c=>({name:c.name,process:String(c.resource.attributes['service.name']),ms:time(c)}))}))
}

// Exposes Git history and local traces, so it exists only under "next dev".
export async function GET(){
 if(process.env.NODE_ENV!=='development')return new Response('Not found',{status:404})
 const [branch,log,status,...rest]=await Promise.all([
  git('branch','--show-current'),
  git('log','-10','--format=%h%x09%ct%x09%s'),
  git('status','--short','--untracked-files=all'),
  tasks(),work(),services(),changes(),
 ])
 const body:Progress={branch,
  commits:log.split('\n').filter(Boolean).map(line=>{
   const [hash,at,...title]=line.split('\t')
   return {hash,at:Number(at)*1000,title:title.join(' ')}
  }),
  files:status.split('\n').filter(Boolean).map(line=>({path:line.slice(3),added:/^(\?\?|A)/.test(line)})),
  tasks:rest[0],work:rest[1],services:rest[2],changes:rest[3]}
 return Response.json(body,{headers:{'Cache-Control':'no-store'}})
}
