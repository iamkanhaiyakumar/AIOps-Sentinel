import {ComponentProps,ReactNode} from 'react'
import {cn} from '@/lib/utils'

const control='block w-full max-w-full min-h-10 rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground disabled:opacity-50'

/** A label with its control. The control is inside, so both always belong together. */
export function Field({label,className,children}:{label:string,className?:string,children:ReactNode}){
 return <label className={cn('block text-sm text-muted-foreground space-y-1.5',className)}><span>{label}</span>{children}</label>
}
export const Input=({className,...props}:ComponentProps<'input'>)=>
 <input className={cn(control,className)} {...props}/>

/** The control of the browser: it works with keyboards, phones and screen readers as it is. */
export const Select=({className,...props}:ComponentProps<'select'>)=>
 <select className={cn(control,className)} {...props}/>
