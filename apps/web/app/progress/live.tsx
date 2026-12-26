'use client'
import {useEffect,useState} from 'react'
import {Brand} from '@/components/brand'
import {ThemeToggle} from '@/components/theme-toggle'
import {Meta,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'
import type {Progress} from './types'

const marks={done:'✓',active:'▶',pending:'○'}
const clock=(value:string|number)=>new Date(value).toLocaleTimeString()

export function Live(){
 const [data,setData]=useState<Progress>()
 const [error,setError]=useState(false)
 useEffect(()=>{
  let active=true
  let timer:ReturnType<typeof setTimeout>
  async function poll(){
   try{
    const res=await fetch('/progress/data',{cache:'no-store'})
    if(!res.ok)throw Error()
    const next=await res.json()
    if(active){setData(next);setError(false)}
   }catch{if(active)setError(true)}
   if(active)timer=setTimeout(poll,3000)
  }
  poll()
  return ()=>{active=false;clearTimeout(timer)}
 },[])
 const done=data?.tasks.filter(t=>t.done).length??0
 const groups=[...new Set(data?.tasks.map(t=>t.group))]
 return <div className="mx-auto max-w-6xl px-5 pb-16">
  <header className="flex flex-wrap items-center gap-4 border-b py-5"><a href="/"><Brand/></a>
   <a href="/overview" className="ml-auto underline">Open dashboard</a><ThemeToggle/></header>
  <main>
  <h1 className="mt-10 text-3xl font-semibold">Build progress</h1>
  {error&&<Notice className="mt-6">Progress data unavailable. Retrying…</Notice>}
  {!data&&!error&&<Text className="mt-6">Loading…</Text>}
  {data&&<div className="grid items-start gap-x-4 md:grid-cols-2">
   <Section title="Working on now" className="md:col-span-2">
    {!data.work&&<Text>No work in progress.</Text>}
    {data.work&&<>
     <p className="mb-4">{data.work.title}{data.work.updated&&<Meta> · updated {clock(data.work.updated)}</Meta>}</p>
     <ol className="space-y-2">{data.work.steps.map(s=><li key={s.text} className={s.state==='pending'?'text-muted-foreground':s.state==='active'?'font-semibold':''}>
      <span aria-label={s.state} className={s.state==='active'?'text-warning':'text-success'}>{marks[s.state]}</span> {s.text}
     </li>)}</ol>
    </>}
   </Section>
   <Section title="Running services">
    {data.services.map(s=><div key={s.name} className="flex justify-between gap-3 border-b py-2">
     {s.name}<Status tone={s.up?'success':'destructive'}>{s.up?`Running · ${s.ms} ms`:'Stopped'}</Status>
    </div>)}
   </Section>
   <Section title="Latest simulation changes">
    {!data.changes.length&&<Text>None recorded yet. Simulate a fault on the dashboard.</Text>}
    {data.changes.map(c=><details key={c.id} className="border-b py-2">
     <summary className="cursor-pointer">{c.service} · {c.fault?'Fault':'Restore'} <Status tone={c.fault||c.failed?'destructive':'success'}>{c.failed?'Failed':c.latency+' ms'}</Status> <Meta>{clock(c.at)}</Meta></summary>
     {c.calls.map((call,i)=><p key={i} className="pl-5 pt-1"><Meta>{call.process} · {call.name} · {call.ms} ms</Meta></p>)}
    </details>)}
   </Section>
   <Section title="Files changed, not committed" meta={data.files.length}>
    {!data.files.length&&<Text>Everything is committed.</Text>}
    {data.files.map(f=><div key={f.path} className="break-all py-1"><Meta>{f.added?'New':'Edited'} · {f.path}</Meta></div>)}
   </Section>
   <Section title="Latest commits" meta={'Branch '+(data.branch||'unknown')}>
    {data.commits.map(c=><div key={c.hash} className="border-b py-2">{c.title}
     <div><Meta>{c.hash} · {new Date(c.at).toLocaleString()}</Meta></div></div>)}
   </Section>
   <Section title="Roadmap" meta={`${done} of ${data.tasks.length} done`} className="md:col-span-2">
    <progress className="mb-5 w-full accent-primary" max={data.tasks.length||1} value={done} aria-label="Tasks done"/>
    <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-4">{groups.map(g=><div key={g}>
     <b>{g}</b>
     <ul className="mt-2 space-y-1">{data.tasks.filter(t=>t.group===g).map(t=><li key={t.id} className={t.done?'':'text-muted-foreground'}>
      <span aria-label={t.done?'done':'pending'}>{t.done?'✓':'○'}</span> {t.id}. {t.name}</li>)}</ul>
    </div>)}</div>
   </Section>
  </div>}
  </main>
 </div>
}
