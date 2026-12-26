import {HTMLAttributes,ReactNode} from 'react'
import {cn} from '@/lib/utils'

export const Card=({className,...props}:HTMLAttributes<HTMLDivElement>)=>
 <div className={cn('rounded-lg border bg-card p-4 sm:p-6',className)} {...props}/>

type Props={title:string,meta?:ReactNode,description?:ReactNode,id?:string,className?:string,children:ReactNode}

/** A titled part of a page. `meta` is a short, changing fact next to the title. */
export function Section({title,meta,description,id,className,children}:Props){
 return <section id={id} aria-label={title} className={cn('mt-10 scroll-mt-20',className)}>
  <div className="mb-4 flex flex-wrap items-baseline gap-x-3">
   <h2 className="text-xl font-semibold">{title}</h2>
   {meta&&<Meta aria-live="polite">{meta}</Meta>}
  </div>
  <Card>{description&&<Text className="mb-4">{description}</Text>}{children}</Card>
 </section>
}

export function PageTitle({title,children}:{title:string,children?:ReactNode}){
 return <><h1 className="mt-10 text-3xl font-semibold tracking-tight sm:text-4xl">{title}</h1>{children&&<Text className="mt-3">{children}</Text>}</>
}

/** Running text in the quieter colour. */
export const Text=({className,...props}:HTMLAttributes<HTMLParagraphElement>)=>
 <p className={cn('text-muted-foreground break-words',className)} {...props}/>

/** Times, counts and other details. */
export const Meta=({className,...props}:HTMLAttributes<HTMLElement>)=>
 <small className={cn('font-mono text-meta text-muted-foreground',className)} {...props}/>

/** One entry of a list. Its parts wrap on narrow screens. */
export const Row=({className,...props}:HTMLAttributes<HTMLElement>)=>
 <article className={cn('flex flex-wrap items-center gap-x-4 gap-y-2 border-b py-3 last:border-b-0',className)} {...props}/>

export const Code=({className,...props}:HTMLAttributes<HTMLElement>)=>
 <code className={cn('font-mono text-meta [overflow-wrap:anywhere]',className)} {...props}/>
