'use client'
import Link from 'next/link'
import {usePathname} from 'next/navigation'
import {createContext,FormEvent,useContext,useEffect,useState} from 'react'
import {Brand} from '@/components/brand'
import {ThemeToggle} from '@/components/theme-toggle'
import {Button} from '@/components/ui/button'
import {Field,Input,Select} from '@/components/ui/field'
import {Card,Meta,Section,Text} from '@/components/ui/section'
import {Notice} from '@/components/ui/status'
import {api} from '@/lib/api'
import {cn} from '@/lib/utils'

export type User={id:string,username:string,role:'admin'|'operator'|'viewer'}

const pages=[['/overview','Overview'],['/monitoring','Monitoring'],['/logs','Logs'],['/map','Service map']]
const Signed=createContext<User|null>(null)

/** The signed-in person. Only for pages inside Access. */
export function useUser(){
 const user=useContext(Signed)
 if(!user)throw Error('Sign in required')
 return user
}

function Credentials({existing=false}:{existing?:boolean}){
 return <>
  <Field label="Username"><Input required name="username" autoComplete="username" minLength={3} maxLength={48}
   pattern="[a-zA-Z0-9_.\-]{3,48}" placeholder="3–48 letters, digits, dots, _ or -"/></Field>
  <Field label="Password"><Input required type="password" name="password" autoComplete={existing?'current-password':'new-password'}
   minLength={12} maxLength={128} placeholder="At least 12 characters"/></Field>
 </>
}

export function Access({children}:{children:React.ReactNode}){
 const path=usePathname()
 const [user,setUser]=useState<User|null>()
 const [signup,setSignup]=useState(false)
 const [error,setError]=useState('')
 const [busy,setBusy]=useState(false)
 // The start page links to /overview?new for people without an account.
 useEffect(()=>setSignup(new URLSearchParams(location.search).has('new')),[])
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
  <a href="/"><Brand/></a>
  <Card className="mt-6 space-y-6">
   <h1 className="text-3xl font-semibold">{signup?'Create workspace':'Sign in'}</h1>
   <Text>{signup?'Your new workspace starts empty. You will be its administrator.':'Use your workspace account to monitor services and incidents.'}</Text>
   <form key={String(signup)} className="space-y-5" onSubmit={submit}>
    <Credentials existing={!signup}/>
    {error&&<Notice>{error}</Notice>}
    <Button type="submit" variant="primary" className="w-full" disabled={busy}>{signup?'Create workspace':'Sign in'}</Button>
   </form>
   <Button className="w-full" disabled={busy} onClick={()=>{setSignup(!signup);setError('')}}>{signup?'Back to sign in':'Create a new workspace'}</Button>
  </Card>
 </main>
 return <Signed.Provider value={user}><div key={user.id}>
  <a href="#main" className="sr-only z-20 rounded bg-card p-3 focus:not-sr-only focus:fixed focus:left-3 focus:top-3">Skip to content</a>
  <header className="z-10 border-b bg-background md:sticky md:top-0">
   <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-5 gap-y-2 px-5 py-3">
    <Link href="/overview"><Brand/></Link>
    <nav aria-label="Pages" className="order-last flex w-full gap-5 overflow-x-auto text-sm md:order-none md:w-auto">
     {pages.map(([to,name])=>{
      const here=path===to
      const look=cn('whitespace-nowrap border-b-2 border-transparent py-1 text-muted-foreground hover:text-foreground',here&&'border-primary text-foreground')
      // The router does not leave /logs?service=Users for /logs. A plain link loads the page afresh.
      return here?<a key={to} href={to} aria-current="page" className={look}>{name}</a>:<Link key={to} href={to} className={look}>{name}</Link>
     })}</nav>
    <div className="ml-auto flex items-center gap-2">
     <span className="hidden max-w-40 truncate sm:inline">{user.username}</span><Meta>{user.role}</Meta>
     <ThemeToggle/><Button size="small" onClick={logout}>Sign out</Button></div>
   </div>
  </header>
  <main id="main" tabIndex={-1} className="mx-auto max-w-6xl px-5 pb-20 focus-visible:ring-0">
   {error&&<Notice className="mt-4">{error}</Notice>}
   {children}
  </main>
 </div></Signed.Provider>
}

export function Members(){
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
 return <Section title="Workspace members" description="Viewers can read incidents. Operators can also simulate faults, approve actions and restore services.">
  {rows.map(row=><div key={row.id} className="flex items-center justify-between gap-3 border-b py-3">
   <span className="min-w-0 break-words">{row.username}</span>
   {row.role==='admin'?<Meta>admin</Meta>:<Select className="w-auto" aria-label={'Role for '+row.username} value={row.role} disabled={busy}
    onChange={e=>update('/'+row.id,'PATCH',{role:e.target.value})}>{options}</Select>}
  </div>)}
  <form onSubmit={add} className="mt-6 grid items-end gap-4 md:grid-cols-4">
   <Credentials/><Field label="Role"><Select name="role">{options}</Select></Field>
   <Button type="submit" variant="primary" disabled={busy}>Add member</Button>
  </form>
  {error&&<Notice className="mt-4">{error}</Notice>}
 </Section>
}
