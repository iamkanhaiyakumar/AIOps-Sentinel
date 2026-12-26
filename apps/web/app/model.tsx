'use client'
import {useEffect,useState} from 'react'
import {Code,Meta,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'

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
 return <Section id="model" title="Observed model" meta={drift&&models?.running&&words[drift.status].toLowerCase()}>
  {error&&<Notice className="mb-3">Model details unavailable. Retrying…</Notice>}
  {models&&!models.running&&<Text>No model is in use. The rules work alone.</Text>}
  {models?.running&&<>
   <Text>Version <Code>{models.running}</Code>{running?.created&&` from ${new Date(running.created).toLocaleDateString()}`} · {models.versions.length} published</Text>
   <Text className="mb-3 mt-2">It only observes, because the rules did better in the comparison
    {running?.scores&&` (F1 ${running.scores.macro_f1.toFixed(3)} against ${running.simple_scores?.macro_f1.toFixed(3)}, on simulated incidents)`}.
    {' '}Its scores say little once the logs differ from its training data.</Text>
   {models.restart_needed&&<Notice tone="warning" className="mb-3">Another version is selected. It is used after a restart.</Notice>}
   {drift?.checks.map(c=>{
    const {name,detail}=describe(c)
    return <Row key={c.check+c.service} className="py-2">
     <b>{name}</b><Meta>{c.logs} {c.logs===1?'log':'logs'}{detail&&' · '+detail}</Meta>
     <Status className="ml-auto" tone={c.status==='drift'?'warning':c.status==='ok'?'success':'neutral'}>{words[c.status]}</Status></Row>
   })}
   {drift&&<Meta className="mt-3 block">Latest logs of the last {drift.hours} hours</Meta>}
  </>}
 </Section>
}
