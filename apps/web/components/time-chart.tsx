'use client'
import {KeyboardEvent,useEffect,useRef,useState} from 'react'
import {cn} from '@/lib/utils'

export type Point={at:number}&Record<string,number|null>
export type Series={key:string,label:string,fill:string,stroke?:string}
type Props={label:string,points:Point[],step:number,series:Series[],kind:'line'|'bars',unit?:string,
 limit?:number,top?:number,height?:number}

const LEFT=44,RIGHT=10,TOP=16,BOTTOM=22
/** 'from – to' of one step, short enough for a tooltip. */
export const span=(at:number,step:number)=>[at,at+step].map(t=>new Date(t).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',...(step<60000&&{second:'2-digit'})})).join(' – ')

/** The next round number of which the half is round too. */
export function roundTop(value:number){
 let size=1
 while(size*10<value)size*=10
 return Math.max([1,2,4,10].map(m=>m*size).find(n=>n>=value)??value,2)
}

/** Values over time, as a line or as stacked bars. Arrow keys move through the steps. */
export function TimeChart({label,points,step,series,kind,unit='',limit,top,height=150}:Props){
 const box=useRef<HTMLDivElement>(null)
 const [width,setWidth]=useState(0)
 const [chosen,setChosen]=useState<number>()
 useEffect(()=>{
  const seen=new ResizeObserver(([entry])=>setWidth(entry.contentRect.width))
  if(box.current)seen.observe(box.current)
  return ()=>seen.disconnect()
 },[])
 const total=(p:Point)=>series.reduce((sum,s)=>sum+(p[s.key]??0),0)
 const high=roundTop(Math.max(top??0,limit??0,...points.map(total)))
 const slot=Math.max(width-LEFT-RIGHT,0)/points.length
 const x=(i:number)=>LEFT+slot*(i+.5)
 const y=(value:number)=>TOP+(height-TOP-BOTTOM)*(1-value/high)
 const time=(at:number)=>new Date(at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})
 const point=chosen===undefined?undefined:points[chosen]
 function keys(e:KeyboardEvent){
  const next={ArrowLeft:(chosen??points.length)-1,ArrowRight:(chosen??-1)+1,Home:0,End:points.length-1}[e.key]
  if(e.key==='Escape')setChosen(undefined)
  if(next===undefined)return
  e.preventDefault()
  setChosen(Math.min(Math.max(next,0),points.length-1))
 }
 function line(key:string){
  // A step without data interrupts the line. Joining over it would invent values.
  let path='',open=false
  points.forEach((p,i)=>{
   const value=p[key]
   if(value===null){open=false;return}
   path+=`${open?'L':'M'}${x(i)} ${y(value)}`
   open=true
  })
  return path
 }
 function bars(p:Point,i:number){
  let base=0
  const wide=Math.max(Math.min(slot-2,24),1),used=series.filter(s=>p[s.key])
  return used.map((s,n)=>{
   const from=y(base),to=y(base+=p[s.key]!)
   const last=n===used.length-1,round=last?Math.min(3,wide/2,from-to):0,tall=Math.max(from-to-(last?0:2),1)
   const left=x(i)-wide/2,up=from-tall
   return <path key={s.key} className={s.fill} d={`M${left} ${from}V${up+round}q0 ${-round} ${round} ${-round}H${left+wide-round}q${round} 0 ${round} ${round}V${from}Z`}/>
  })
 }
 return <div ref={box} className="relative" style={{height}}>
  {width>0&&<svg width={width} height={height} role="img" aria-label={label+'. Use the arrow keys to read the values.'} tabIndex={0}
   onKeyDown={keys} onBlur={()=>setChosen(undefined)} onPointerLeave={()=>setChosen(undefined)}
   onPointerMove={e=>{const i=Math.floor((e.clientX-e.currentTarget.getBoundingClientRect().left-LEFT)/slot);setChosen(i>=0&&i<points.length?i:undefined)}}>
   {[0,high/2,high].map(v=><g key={v}><line x1={LEFT} x2={width-RIGHT} y1={y(v)} y2={y(v)} className="stroke-border"/>
    <text x={LEFT-6} y={y(v)+4} textAnchor="end" className="fill-muted-foreground text-[11px] tabular-nums">{v.toLocaleString()}</text></g>)}
   {[0,Math.floor(points.length/2),points.length-1].map((i,n)=><text key={i} x={x(i)} y={height-5} textAnchor={(['start','middle','end'] as const)[n]}
    className="fill-muted-foreground text-[11px]">{time(points[i].at)}</text>)}
   {point&&<line x1={x(chosen!)} x2={x(chosen!)} y1={TOP} y2={height-BOTTOM} className="stroke-input"/>}
   {kind==='bars'&&points.map((p,i)=><g key={p.at}>{bars(p,i)}</g>)}
   {limit!==undefined&&<><line x1={LEFT} x2={width-RIGHT} y1={y(limit)} y2={y(limit)} strokeWidth="1.5" strokeDasharray="6 4" className="stroke-muted-foreground"/>
    <text x={LEFT+4} y={y(limit)-5} className="fill-muted-foreground text-[11px]">Limit {limit} {unit}</text></>}
   {kind==='line'&&series.map(s=><g key={s.key}><path d={line(s.key)} fill="none" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" className={s.stroke}/>
    {points.map((p,i)=>p[s.key]!==null&&(i===chosen||(points[i-1]?.[s.key]??null)===null&&(points[i+1]?.[s.key]??null)===null)
     &&<circle key={p.at} cx={x(i)} cy={y(p[s.key]!)} r="4" strokeWidth="2" className={cn(s.fill,'stroke-card')}/>)}</g>)}
  </svg>}
  {point&&<div role="status" className="pointer-events-none absolute top-0 z-10 whitespace-nowrap rounded-md border bg-card px-3 py-2 text-meta shadow-lg"
   style={x(chosen!)>width/2?{right:width-x(chosen!)+10}:{left:x(chosen!)+10}}>
   <div className="text-muted-foreground">{span(point.at,step)}</div>
   {series.map(s=><div key={s.key} className="flex items-center gap-2"><Swatch className={s.fill}/><b>{point[s.key]===null?'No data':`${point[s.key]!.toLocaleString()} ${unit}`}</b> {s.label}</div>)}
  </div>}
 </div>
}

const Swatch=({className}:{className:string})=><svg width="10" height="10" aria-hidden><rect width="10" height="10" rx="2" className={className}/></svg>

export function Legend({series}:{series:Series[]}){
 return <ul className="flex flex-wrap gap-x-4 text-meta text-muted-foreground">{series.map(s=><li key={s.key} className="flex items-center gap-1.5"><Swatch className={s.fill}/>{s.label}</li>)}</ul>
}
