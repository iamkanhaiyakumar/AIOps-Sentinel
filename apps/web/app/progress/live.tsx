'use client'
import {useEffect,useState} from 'react'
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
 return <main className="max-w-6xl mx-auto px-5 pb-16">
  <header className="flex flex-wrap items-center gap-4 py-6 border-b border-slate-800">
   <h1 className="text-3xl font-semibold">Build progress</h1>
   <a href="/" className="ml-auto underline">Open dashboard</a>
  </header>
  {error&&<p role="alert" className="warn mt-6">Progress data unavailable. Retrying…</p>}
  {!data&&!error&&<p className="mt-6">Loading…</p>}
  {data&&<div className="grid md:grid-cols-2 gap-4 mt-6 items-start">
   <section className="md:col-span-2">
    <h2 className="text-xl font-semibold mb-1">Working on now</h2>
    {!data.work&&<p>No work in progress.</p>}
    {data.work&&<>
     <p className="mb-4">{data.work.title}{data.work.updated&&<small> · updated {clock(data.work.updated)}</small>}</p>
     <ol className="space-y-2">{data.work.steps.map(s=><li key={s.text} className={s.state==='pending'?'opacity-60':s.state==='active'?'font-bold':''}>
      <span className={s.state==='active'?'warn':''} aria-label={s.state}>{marks[s.state]}</span> {s.text}
     </li>)}</ol>
    </>}
   </section>
   <section>
    <h2 className="text-xl font-semibold mb-4">Running services</h2>
    {data.services.map(s=><div key={s.name} className="flex justify-between gap-3 py-2 border-b border-slate-800">
     {s.name}<span className={s.up?'':'warn'}>● {s.up?`Running · ${s.ms} ms`:'Stopped'}</span>
    </div>)}
   </section>
   <section>
    <h2 className="text-xl font-semibold mb-4">Latest simulation changes</h2>
    {!data.changes.length&&<p>None recorded yet. Simulate a latency spike on the dashboard.</p>}
    {data.changes.map(c=><details key={c.id} className="py-2 border-b border-slate-800">
     <summary className="cursor-pointer">{c.service} · {c.fault?'Spike':'Restore'} <span className={c.fault||c.failed?'warn':''}>{c.failed?'Failed':c.latency+' ms'}</span> <small>{clock(c.at)}</small></summary>
     {c.calls.map((call,i)=><p key={i} className="pl-5 pt-1"><small>{call.process} · {call.name} · {call.ms} ms</small></p>)}
    </details>)}
   </section>
   <section>
    <h2 className="text-xl font-semibold mb-4">Files changed, not committed <small>· {data.files.length}</small></h2>
    {!data.files.length&&<p>Everything is committed.</p>}
    {data.files.map(f=><div key={f.path} className="py-1 break-all"><small>{f.added?'New':'Edited'} · {f.path}</small></div>)}
   </section>
   <section>
    <h2 className="text-xl font-semibold mb-1">Latest commits</h2>
    <p className="mb-3"><small>Branch {data.branch||'unknown'}</small></p>
    {data.commits.map(c=><div key={c.hash} className="py-2 border-b border-slate-800">{c.title}
     <div><small>{c.hash} · {new Date(c.at).toLocaleString()}</small></div></div>)}
   </section>
   <section className="md:col-span-2">
    <h2 className="text-xl font-semibold mb-3">Roadmap <small>· {done} of {data.tasks.length} done</small></h2>
    <progress className="w-full mb-5" max={data.tasks.length||1} value={done} aria-label="Tasks done"/>
    <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-6">{groups.map(g=><div key={g}>
     <b>{g}</b>
     <ul className="mt-2 space-y-1">{data.tasks.filter(t=>t.group===g).map(t=><li key={t.id} className={t.done?'':'opacity-60'}>
      <span aria-label={t.done?'done':'pending'}>{t.done?'✓':'○'}</span> {t.id}. {t.name}</li>)}</ul>
    </div>)}</div>
   </section>
  </div>}
 </main>
}
