'use client'
import {useEffect,useState} from 'react'

type State='ok'|'drift'|'unknown'
type Version={version:string,created:string|null,scores?:Record<string,number>,simple_scores?:Record<string,number>}
type Models={running:string|null,restart_needed:boolean,versions:Version[]}
type Check={check:'messages'|'inputs'|'agreement'|'duration',service:string|null,status:State,logs:number,
 share?:number|null,before_ms?:number,after_ms?:number}
type Drift={status:State,hours:number,logs:number,checks:Check[]}
const words:Record<State,string>={ok:'As in training',drift:'Changed',unknown:'Not enough logs yet'}
const percent=(value?:number|null)=>Math.round((value??0)*100)+'%'

function describe(c:Check){
 if(c.check==='duration')return {name:`Normal speed of ${c.service}`,
  detail:c.after_ms===undefined?'':`usually ${c.before_ms} ms, now ${c.after_ms} ms`}
 const name={messages:'Kinds of messages',inputs:'Measurements of problems',agreement:'Agreement with the rules'}[c.check]
 const detail={messages:'new',inputs:'outside the known range',agreement:'judged differently'}[c.check]
 return {name,detail:c.status==='unknown'?'':`${percent(c.share)} ${detail}`}
}

export function Model(){
 const [models,setModels]=useState<Models>()
 const [drift,setDrift]=useState<Drift>()
 const [error,setError]=useState(false)
 useEffect(()=>{
  let active=true
  let timer:ReturnType<typeof setTimeout>
  async function poll(){
   try{
    const answers=await Promise.all(['/api/models','/api/models/drift'].map(url=>fetch(url,{cache:'no-store'})))
    if(answers.some(res=>!res.ok))throw Error()
    const [found,report]=await Promise.all(answers.map(res=>res.json()))
    if(active){setModels(found);setDrift(report);setError(false)}
   }catch{if(active)setError(true)}
   if(active)timer=setTimeout(poll,15000)
  }
  poll()
  return ()=>{active=false;clearTimeout(timer)}
 },[])
 const running=models?.versions.find(v=>v.version===models.running)
 return <>
  <h2 className="text-xl font-semibold mt-10 mb-4">Observed model{drift&&models?.running&&<small aria-live="polite"> · {words[drift.status].toLowerCase()}</small>}</h2>
  <section aria-label="Observed model">
   {error&&<p role="alert" className="warn">Model details unavailable. Retrying…</p>}
   {models&&!models.running&&<p>No model is in use. The rules work alone.</p>}
   {models?.running&&<>
    <p>Version <code>{models.running}</code>{running?.created&&` from ${new Date(running.created).toLocaleDateString()}`} · {models.versions.length} published</p>
    <p className="mt-2 mb-3">It only observes, because the rules did better in the comparison
     {running?.scores&&` (F1 ${running.scores.macro_f1.toFixed(3)} against ${running.simple_scores?.macro_f1.toFixed(3)}, on simulated incidents)`}.
     {' '}Its scores say little once the logs differ from its training data.</p>
    {models.restart_needed&&<p className="warn mb-3">Another version is selected. It is used after a restart.</p>}
    {drift?.checks.map(c=>{
     const {name,detail}=describe(c)
     return <div key={c.check+c.service} className="flex flex-wrap gap-x-4 gap-y-1 py-2 items-center border-b border-slate-800">
      <b>{name}</b><small>{c.logs} {c.logs===1?'log':'logs'}{detail&&' · '+detail}</small>
      <span className={'ml-auto '+(c.status==='drift'?'warn':'')}>{words[c.status]}</span></div>
    })}
    {drift&&<p className="mt-3"><small>Latest logs of the last {drift.hours} hours</small></p>}
   </>}
  </section>
 </>
}
