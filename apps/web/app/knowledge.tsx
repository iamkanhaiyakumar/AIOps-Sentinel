'use client'
import {FormEvent,useEffect,useRef,useState} from 'react'
import {Button} from '@/components/ui/button'
import {Field,Input} from '@/components/ui/field'
import {Meta,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status} from '@/components/ui/status'

type Doc={id:number,title:string,format:string,version:number,updated:number,parts:number,searchable:boolean}
type Passage={number:number,document:number,title:string,heading:string,page:number|null,content:string,relevant:boolean|null}
type Found={answer:{source:number,text:string}[],passages:Passage[],methods:string[]}
type Opened={id:number,title:string,parts:{heading:string,page:number|null,content:string}[]}
const headers={'X-Sentinel':'1'}

export function Knowledge({role}:{role:string}){
 const [docs,setDocs]=useState<Doc[]>()
 const [meaning,setMeaning]=useState(true)
 const [error,setError]=useState(false)
 const [notice,setNotice]=useState('')
 const [busy,setBusy]=useState(false)
 const [question,setQuestion]=useState('')
 const [found,setFound]=useState<Found>()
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
   if(id===version.current){setDocs(body.documents);setMeaning(body.meaning);setError(false)}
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
   setFound(undefined)
   if(opened?.id===doc.id)setOpened(undefined)
   await load()
  }
 }
 async function search(e:FormEvent){
  e.preventDefault()
  const res=await send('/api/documents/search',{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({question,limit:3})})
  if(res)setFound(await res.json())
 }
 async function open(id:number){
  if(opened?.id===id)return setOpened(undefined)
  const res=await send('/api/documents/'+id,{})
  if(res)setOpened(await res.json())
 }
 return <Section id="knowledge" title="Knowledge base" meta={docs&&`${docs.length} ${docs.length===1?'document':'documents'}`}>
  {error&&<Notice className="mb-3">Documents unavailable. Retrying…</Notice>}
  {notice&&<Notice tone="neutral" className="mb-3">{notice}</Notice>}
  {docs&&docs.length>0&&<form onSubmit={search} className="mb-6">
   <div className="flex flex-wrap items-end gap-3">
    <Field label="Ask your documents" className="min-w-0 flex-1 basis-60"><Input value={question} minLength={3} maxLength={500} required
     placeholder="Why is the process using so much memory?" onChange={e=>setQuestion(e.target.value)}/></Field>
    <Button type="submit" variant="primary" disabled={busy}>Search</Button></div>
   {!meaning&&<Text className="mt-2">This server finds documents by their words only.</Text>}
  </form>}
  {found&&<div className="mb-8" aria-label="Search results">
   {found.answer.length?<div className="mb-4"><h3 className="font-semibold">From your documents</h3>
    {found.answer.map((q,i)=><p key={i} className="mt-2 break-words">“{q.text}” <a className="text-primary underline" href={'#source-'+q.source}>[{q.source}]</a></p>)}</div>
    :<Text className="mb-3">{!found.passages.length?'No passage was found.'
     :found.methods.includes('reranking')?'Your documents do not seem to answer this. The nearest passages:':'The nearest passages:'}</Text>}
   {found.passages.map(p=><article key={p.number} id={'source-'+p.number} className="scroll-mt-20 border-b py-3">
    <b>[{p.number}] {p.heading||p.title}</b> <Meta>{p.title}{p.page&&`, page ${p.page}`}</Meta>
    <Text className="mt-2 whitespace-pre-line">{p.content}</Text></article>)}
  </div>}
  {docs&&!docs.length&&<Text className="mb-3">No documents yet.{edit&&' Add your own, or start with the runbooks of this project.'}</Text>}
  {docs?.map(d=><Row key={d.id} className="py-2">
   <b className="min-w-0 break-words">{d.title}</b><Meta>{d.format} · version {d.version} · {new Date(d.updated).toLocaleDateString()}</Meta>
   {meaning&&!d.searchable&&<Status tone="warning">Being prepared for search by meaning</Status>}
   <div className="ml-auto flex">
    <Button variant="ghost" size="small" disabled={busy} aria-expanded={opened?.id===d.id} aria-label={'Read '+d.title} onClick={()=>open(d.id)}>{opened?.id===d.id?'Close':'Read'}</Button>
    {role==='admin'&&<Button variant="ghost" size="small" disabled={busy} aria-label={'Delete '+d.title} onClick={()=>remove(d)}>Delete</Button>}</div>
   {opened?.id===d.id&&<div className="basis-full space-y-4 border-l-2 pl-4">{opened.parts.map((p,i)=><div key={i}>
    {(p.heading||p.page)&&<Meta>{p.heading}{p.page&&` page ${p.page}`}</Meta>}
    <Text className="whitespace-pre-line">{p.content}</Text></div>)}</div>}
  </Row>)}
  {edit&&docs&&<form onSubmit={upload} className="mt-5 flex flex-wrap items-end gap-3">
   <Field label="Markdown, text or PDF, up to 1 MB"><Input ref={file} type="file" accept=".md,.markdown,.txt,.pdf" className="file:mr-3 file:border-0 file:bg-transparent file:text-foreground"/></Field>
   <Button type="submit" disabled={busy}>Add document</Button>
   {!docs.length&&<Button disabled={busy} onClick={starter}>Add starter runbooks</Button>}
  </form>}
 </Section>
}
