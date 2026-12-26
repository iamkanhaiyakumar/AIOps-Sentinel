import {ButtonHTMLAttributes} from 'react'
import {Slot} from '@radix-ui/react-slot'
import {cva,type VariantProps} from 'class-variance-authority'
import {cn} from '@/lib/utils'

const styles=cva('inline-flex items-center justify-center rounded-md text-sm transition-colors disabled:opacity-50 disabled:pointer-events-none',{
 variants:{
  variant:{
   primary:'bg-primary text-primary-foreground font-semibold hover:bg-primary/85',
   secondary:'bg-secondary text-secondary-foreground border border-input hover:border-ring',
   ghost:'text-foreground underline-offset-4 hover:underline',
  },
  size:{default:'min-h-10 px-4 py-2',small:'min-h-8 px-3 py-1'},
 },
 defaultVariants:{variant:'secondary',size:'default'},
})

type Props=ButtonHTMLAttributes<HTMLButtonElement>&VariantProps<typeof styles>&{asChild?:boolean}

/** `asChild` gives a link the look of a button and keeps it a link. */
export function Button({variant,size,asChild,className,type,...props}:Props){
 const look=cn(styles({variant,size}),className)
 return asChild?<Slot className={look} {...props}/>:<button type={type??'button'} className={look} {...props}/>
}
