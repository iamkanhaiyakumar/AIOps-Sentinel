'use client'
import {useEffect,useState} from 'react'
import {Button} from './ui/button'
import {THEME} from '@/lib/theme'

export function ThemeToggle(){
 const [light,setLight]=useState(false)
 useEffect(()=>setLight(document.documentElement.dataset.theme==='light'),[])
 function change(){
  const next=!light
  setLight(next)
  if(next)document.documentElement.dataset.theme='light'
  else delete document.documentElement.dataset.theme
  // Without storage the choice only lasts until the page is loaded again.
  try{localStorage.setItem(THEME,next?'light':'dark')}catch{}
 }
 return <Button size="small" onClick={change}>{light?'Dark theme':'Light theme'}</Button>
}
