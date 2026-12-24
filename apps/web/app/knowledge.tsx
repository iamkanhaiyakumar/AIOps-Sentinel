'use client'
import {FormEvent,useEffect,useRef,useState} from 'react'

type Doc={id:number,title:string,format:string,version:number,updated:number,parts:number,searchable:boolean}
type Passage={document:number,title:string,heading:string,page:number|null,content:string,score:number}
type Opened={id:number,title:string,parts:{heading:string,page:number|null,content:string}[]}
const headers={'X-Sentinel':'1'}

export function Knowledge({role}:{role:string}){
 const [docs,setDocs]=useState<Doc[]>()
 const [ready,setReady]=useState(true)
 const [error,setError]=useState(false)
 const [notice,setNotice]=useState('')
 const [busy,setBusy]=useState(false)
 const [question,setQuestion]=useState('')
 const [found,setFound]=useState<Passage[]>()
 const [opened,setOpened]=useState<Opened>()
 const file=useRef<HTMLInputElement>(null)
 const version=useRef(0)
 const edit=role!=='viewer'
 async function load(){
  const id=++version.current
  try{
   const res=await fetch('/api/documents',{cache:'no-store'})
   if(!res.ok)throw Error()
   const body=await res.json()
   if(id===version.current){setDocs(body.documents);setReady(body.search);setError(false)}
  }catch{if(id===version.current)setError(true)}
 }
 useEffect(()=>{
  load()
  const timer=setInterval(load,5000)
  return ()=>{clearInterval(timer);version.current++}
 },[])
 /** Runs one request and shows what went wrong. */
 async function send(url:string,options:RequestInit){
  setBusy(true);setNotice('')
  try{
   const res=await fetch(url,{...options,headers:{...headers,...options.headers}})
   if(res.ok)return res
   const detail=(await res.json().catch(()=>null))?.detail
   setNotice((typeof detail==='string'?detail:'The request failed')+'.')
  }catch{setNotice('The server cannot be reached. Try again.')}
  finally{setBusy(false)}
 }
 async function upload(e:FormEvent){
  e.preventDefault()
  const chosen=file.current?.files?.[0]
  if(!chosen)return setNotice('Choose a file first.')
  const body=new FormData()
  body.append('file',chosen)
  const res=await send('/api/documents',{method:'POST',body})
  if(!res)return
  const {title,changed}=await res.json()
  setNotice(changed?`“${title}” was saved.`:`“${title}” has not changed.`)
  if(file.current)file.current.value=''
  await load()
 }
 async function starter(){
  if(await send('/api/documents/starter',{method:'POST'}))await load()
 }
 async function remove(doc:Doc){
  if(!confirm(`Delete “${doc.title}”? This cannot be undone.`))return
  if(await send('/api/documents/'+doc.id,{method:'DELETE'})){
   setFound(found?.filter(p=>p.document!==doc.id))
   if(opened?.id===doc.id)setOpened(undefined)
   await load()
  }
 }
 async function search(e:FormEvent){
  e.preventDefault()
  const res=await send('/api/documents/search',{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({question,limit:3})})
  if(res)setFound((await res.json()).passages)
 }
 async function open(id:number){
  if(opened?.id===id)return setOpened(undefined)
  const res=await send('/api/documents/'+id,{})
  if(res)setOpened(await res.json())
 }
 return <>
  <h2 className="text-xl font-semibold mt-10 mb-4">Knowledge base{docs&&<small> · {docs.length} {docs.length===1?'document':'documents'}</small>}</h2>
  <section aria-label="Knowledge base">
   {error&&<p role="alert" className="warn">Documents unavailable. Retrying…</p>}
   {notice&&<p role="status" className="warn mb-3">{notice}</p>}
   {docs&&docs.length>0&&(ready?<form onSubmit={search} className="mb-4">
    <label>Search by meaning<input value={question} minLength={3} maxLength={500} required
     placeholder="Why is the process using so much memory?" onChange={e=>setQuestion(e.target.value)}/></label>
    <button className="primary w-auto mt-3" disabled={busy}>Search</button>
   </form>:<p className="mb-4">Search is not set up on this server. Documents can be read.</p>)}
   {found&&<div className="mb-6" aria-label="Search results">
    {!found.length&&<p>No passage was found.</p>}
    {found.map((p,i)=><article key={i} className="py-3 border-b border-slate-800">
     <b>{p.heading||p.title}</b> <small>{p.title}{p.page&&`, page ${p.page}`} · similarity {p.score.toFixed(2)}</small>
     <p className="mt-2 whitespace-pre-line break-words">{p.content}</p></article>)}
   </div>}
   {docs&&!docs.length&&<p className="mb-3">No documents yet.{edit&&' Add your own, or start with the runbooks of this project.'}</p>}
   {docs?.map(d=><div key={d.id} className="py-2 border-b border-slate-800">
    <div className="flex flex-wrap gap-x-4 gap-y-1 items-center">
     <b className="break-words min-w-0">{d.title}</b><small>{d.format} · version {d.version} · {new Date(d.updated).toLocaleDateString()}</small>
     {ready&&!d.searchable&&<small className="warn">Being prepared for search</small>}
     <span className="ml-auto flex">
      <button type="button" className="link" disabled={busy} aria-expanded={opened?.id===d.id} aria-label={'Read '+d.title} onClick={()=>open(d.id)}>{opened?.id===d.id?'Close':'Read'}</button>
      {role==='admin'&&<button type="button" className="link" disabled={busy} aria-label={'Delete '+d.title} onClick={()=>remove(d)}>Delete</button>}
     </span>
    </div>
    {opened?.id===d.id&&opened.parts.map((p,i)=><div key={i} className="my-3">
     {(p.heading||p.page)&&<small>{p.heading}{p.page&&` page ${p.page}`}</small>}
     <p className="whitespace-pre-line break-words">{p.content}</p></div>)}
   </div>)}
   {edit&&docs&&<form onSubmit={upload} className="mt-4 flex flex-wrap gap-3 items-end">
    <label>Markdown, text or PDF, up to 1 MB<input ref={file} type="file" accept=".md,.markdown,.txt,.pdf"/></label>
    <button className="w-auto" disabled={busy}>Add document</button>
    {!docs.length&&<button type="button" className="w-auto" disabled={busy} onClick={starter}>Add starter runbooks</button>}
   </form>}
  </section>
 </>
}
