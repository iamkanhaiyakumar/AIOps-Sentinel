import {ReactNode} from 'react'
import {cva,type VariantProps} from 'class-variance-authority'
import {cn} from '@/lib/utils'

const styles=cva('inline-flex items-center gap-1.5 text-meta font-mono',{
 variants:{tone:{
  neutral:'text-muted-foreground',success:'text-success',warning:'text-warning',destructive:'text-destructive',
 }},
 defaultVariants:{tone:'neutral'},
})
export type Tone=NonNullable<VariantProps<typeof styles>['tone']>

const shapes:Record<Tone,ReactNode>={
 neutral:<circle cx="6" cy="6" r="4" fill="none" stroke="currentColor" strokeWidth="1.6"/>,
 success:<circle cx="6" cy="6" r="5"/>,
 warning:<path d="M6 1 11.5 11H.5Z"/>,
 destructive:<rect x="1.5" y="1.5" width="9" height="9" transform="rotate(45 6 6)"/>,
}

/** A state in words. The shape differs too, so that nobody has to tell colours apart. */
export function Status({tone='neutral',className,children}:{tone?:Tone,className?:string,children:ReactNode}){
 return <span className={cn(styles({tone}),className)}>
  <svg width="10" height="10" viewBox="0 0 12 12" fill="currentColor" aria-hidden className="shrink-0">{shapes[tone??'neutral']}</svg>{children}</span>
}

/** Something the person should know now. Screen readers announce it. */
export function Notice({tone='destructive',className,children}:{tone?:Tone,className?:string,children:ReactNode}){
 const edge={neutral:'border-border',success:'border-success/50',warning:'border-warning/50',destructive:'border-destructive/50'}[tone]
 return <p role={tone==='destructive'?'alert':'status'} className={cn('rounded-md border bg-card px-3 py-2 text-sm text-foreground',edge,className)}>{children}</p>
}
