'use client'
import {useEffect,useState,FormEvent} from 'react'

export type User={id:string,username:string,role:'admin'|'operator'|'viewer'}

async function api(path:string, method='GET', body?:object){
 const res=await fetch('/api/'+path,{method,headers:{'X-Sentinel':'1','Content-Type':'application/json'},
  body:body?JSON.stringify(body):undefined,cache:'no-store'})
 if(res.status===204)return
 // The proxy answers in plain text when the API is down.
 const data=await res.json().catch(()=>{throw Error('API unavailable. Please retry in a moment.')})
 if(!res.ok)throw Error(data.detail||'Request failed')
 return data
}

function Credentials({existing=false}:{existing?:boolean}){
 return <>
  <label>Username<input required name="username" autoComplete="username" minLength={3} maxLength={48}
   pattern="[a-zA-Z0-9_.\-]{3,48}" placeholder="3–48 letters, digits, dots, _ or -"/></label>
  <label>Password<input required type="password" name="password" autoComplete={existing?'current-password':'new-password'}
   minLength={12} maxLength={128} placeholder="At least 12 characters"/></label>
 </>
}

export function Access({children}:{children:(user:User)=>React.ReactNode}){
 const [user,setUser]=useState<User|null>()
 const [signup,setSignup]=useState(false)
 const [error,setError]=useState('')
 const [busy,setBusy]=useState(false)
 useEffect(()=>{
  let active=true
  async function refresh(){
   try{const result=await api('auth/me');if(active)setUser(result)}
   catch{if(active)setUser(null)}
  }
  refresh()
  const timer=setInterval(refresh,5000)
  return ()=>{active=false;clearInterval(timer)}
 },[user?.id])
 async function submit(e:FormEvent<HTMLFormElement>){
  e.preventDefault()
  setBusy(true);setError('')
  try{setUser(await api(signup?'auth/signup':'auth/login','POST',Object.fromEntries(new FormData(e.currentTarget))))}
  catch(err){setError((err as Error).message)}
  finally{setBusy(false)}
 }
 async function logout(){
  try{await api('auth/logout','POST');setUser(null);setSignup(false);setError('')}
  catch{setError('Sign out failed. Please retry.')}
 }
 if(user===undefined)return <main className="p-10">Checking session…</main>
 if(!user)return <main className="mx-auto max-w-md px-5 pt-[12vh]">
  <section className="space-y-6">
   <span>◆ AIOps Sentinel</span>
   <h1 className="text-3xl font-semibold">{signup?'Create workspace':'Sign in'}</h1>
   <p>{signup?'Your new workspace starts empty. You will be its administrator.':'Use your workspace account to monitor services and incidents.'}</p>
   <form key={String(signup)} className="space-y-5" onSubmit={submit}>
    <Credentials existing={!signup}/>
    {error&&<p role="alert" className="warn">{error}</p>}
    <button className="primary" disabled={busy}>{signup?'Create workspace':'Sign in'}</button>
   </form>
   <button disabled={busy} onClick={()=>{setSignup(!signup);setError('')}}>{signup?'Back to sign in':'Create a new workspace'}</button>
  </section>
 </main>
 return <div key={user.id}>
  <nav className="max-w-6xl mx-auto flex gap-4 items-center px-5 pt-5 flex-wrap">
   <b>{user.username}</b><span>{user.role}</span>
   <button className="ml-auto w-auto" onClick={logout}>Sign out</button>
   {error&&<p role="alert">{error}</p>}
  </nav>
  {children(user)}
  {user.role==='admin'&&<Members/>}
 </div>
}

function Members(){
 const [rows,setRows]=useState<User[]>([])
 const [error,setError]=useState('')
 const [busy,setBusy]=useState(false)
 async function update(path='',method='GET',body?:object){
  setBusy(true);setError('')
  try{setRows(await api('members'+path,method,body));return true}
  catch(err){setError((err as Error).message);return false}
  finally{setBusy(false)}
 }
 useEffect(()=>{update()},[])
 async function add(e:FormEvent<HTMLFormElement>){
  e.preventDefault()
  const form=e.currentTarget
  if(await update('','POST',Object.fromEntries(new FormData(form))))form.reset()
 }
 const options=<><option value="viewer">Viewer</option><option value="operator">Operator</option></>
 return <aside className="max-w-6xl mx-auto px-5 pb-16">
  <h2 className="text-xl font-semibold mb-4">Workspace members</h2>
  <section>
   <p>Viewers can read incidents. Operators can also simulate faults and restore services.</p>
   {rows.map(row=><div key={row.id} className="flex items-center justify-between border-b border-slate-700 py-3">
    {row.username}
    {row.role==='admin'?<span>Admin</span>:<select aria-label={'Role for '+row.username} value={row.role} disabled={busy}
     onChange={e=>update('/'+row.id,'PATCH',{role:e.target.value})}>{options}</select>}
   </div>)}
   <form onSubmit={add} className="grid md:grid-cols-4 gap-4 items-end mt-6">
    <Credentials/><label>Role<select name="role">{options}</select></label>
    <button className="primary" disabled={busy}>Add member</button>
   </form>
   {error&&<p role="alert" className="warn">{error}</p>}
  </section>
 </aside>
}
