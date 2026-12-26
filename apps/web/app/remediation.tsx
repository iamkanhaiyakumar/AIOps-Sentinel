'use client'
import {useState} from 'react'
import {Button} from '@/components/ui/button'
import {Card,Meta} from '@/components/ui/section'
import {Notice,Status,Tone} from '@/components/ui/status'

export type Proposal={id:number,title:string,service:string,status:string,plan:string[],
 decided_by:string|null,result:string|null,valid_until:number}
const states:Record<string,string>={proposed:'Waiting for approval',rejected:'Rejected',
 replaced:'Replaced by a newer proposal',expired:'Expired. Investigate again for a new proposal.',
 running:'Running',succeeded:'Done',not_needed:'Not needed',rolled_back:'Undone',failed:'Failed'}
const tones:Record<string,Tone>={proposed:'warning',running:'warning',succeeded:'success',not_needed:'success',
 rolled_back:'destructive',failed:'destructive'}

export function Remediation({proposal:p,manage,onChange}:{proposal:Proposal,manage:boolean,onChange:(p:Proposal)=>void}){
 const [busy,setBusy]=useState(false)
 const [notice,setNotice]=useState('')
 async function decide(decision:'approve'|'reject'){
  setBusy(true);setNotice('')
  try{
   const res=await fetch(`/api/remediations/${p.id}/${decision}`,{method:'POST',headers:{'X-Sentinel':'1'}})
   if(res.status===409)setNotice('This proposal is no longer open. Investigate again.')
   else if(!res.ok)throw Error()
   else onChange(await res.json())
  }catch{setNotice('The request failed. Reload the report to see what happened.')}
  setBusy(false)
 }
 return <Card className="space-y-3 bg-background/50 sm:p-4" aria-label="Proposed action">
  <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1"><h3 className="font-semibold">Proposed action: {p.title}</h3>
   <Status tone={tones[p.status]}>{states[p.status]??p.status}{p.decided_by&&` · decided by ${p.decided_by}`}</Status></div>
  <ol className="list-decimal pl-5">{p.plan.map(s=><li key={s}>{s}</li>)}</ol>
  {p.result&&<p>{p.result}</p>}
  {notice&&<Notice>{notice}</Notice>}
  {p.status==='proposed'&&(manage?<div className="flex flex-wrap gap-2">
   <Button variant="primary" disabled={busy} onClick={()=>decide('approve')}>{busy?'Working…':'Approve and run'}</Button>
   <Button disabled={busy} onClick={()=>decide('reject')}>Reject</Button></div>
   :<Meta>An operator can approve it until {new Date(p.valid_until).toLocaleTimeString()}.</Meta>)}
 </Card>
}
