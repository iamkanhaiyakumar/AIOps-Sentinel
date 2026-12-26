import {useEffect,useState} from 'react'

/** Calls the API. Errors carry a text that can be shown to the person. */
export async function api(path:string,method='GET',body?:object){
 const res=await fetch('/api/'+path,{method,headers:{'X-Sentinel':'1','Content-Type':'application/json'},
  body:body?JSON.stringify(body):undefined,cache:'no-store'})
 if(res.status===204)return
 // The proxy answers in plain text when the API is down.
 const data=await res.json().catch(()=>{throw Error('API unavailable. Please retry in a moment.')})
 if(!res.ok)throw Error(data.detail||'Request failed')
 return data
}

/** Loads something again and again. The last answer stays while a new one is on its way or fails. */
export function usePoll<T>(path:string,ms=5000){
 const [found,setFound]=useState<{path:string,data:T}>()
 const [error,setError]=useState(false)
 const [round,setRound]=useState(0)
 useEffect(()=>{
  let active=true
  let timer:ReturnType<typeof setTimeout>
  async function poll(){
   try{const data=await api(path);if(active){setFound({path,data});setError(false)}}
   catch{if(active)setError(true)}
   if(active)timer=setTimeout(poll,ms)
  }
  poll()
  return ()=>{active=false;clearTimeout(timer)}
 },[path,ms,round])
 return {data:found?.data,current:found?.path===path,error,reload:()=>setRound(r=>r+1)}
}
