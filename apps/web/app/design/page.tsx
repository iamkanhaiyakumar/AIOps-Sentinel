import {notFound} from 'next/navigation'
import type {Metadata} from 'next'
import {Brand} from '@/components/brand'
import {ThemeToggle} from '@/components/theme-toggle'
import {Button} from '@/components/ui/button'
import {Field,Input,Select} from '@/components/ui/field'
import {Code,Meta,Row,Section,Text} from '@/components/ui/section'
import {Notice,Status,Tone} from '@/components/ui/status'

export const metadata:Metadata={title:'Design'}
const colours=['background','card','muted','border','input','foreground','muted-foreground','primary','success','warning','destructive']
const tones:[Tone,string][]=[['success','Healthy, recovered, done'],['warning','Needs a look or a decision'],['destructive','Broken, failed or open'],['neutral','No judgement']]

/** Every shared component in one place, only while developing. */
export default function Page(){
 if(process.env.NODE_ENV!=='development')notFound()
 return <div className="mx-auto max-w-6xl px-5 pb-20">
  <header className="flex items-center border-b py-5"><a href="/"><Brand/></a><div className="ml-auto"><ThemeToggle/></div></header>
  <main>
   <h1 className="mt-10 text-3xl font-semibold">Design system</h1>
   <Text className="mt-3">Screens are built from these parts. Switch the theme to check both.</Text>
   <Section title="Colours"><div className="grid grid-cols-2 gap-4 sm:grid-cols-4">{colours.map(c=><div key={c}>
    <div className="h-12 rounded-md border" style={{background:`rgb(var(--${c}))`}}/><Meta>{c}</Meta></div>)}</div></Section>
   <Section title="Status" description="A word, a shape and a colour. Never a colour alone.">{tones.map(([tone,text])=><Row key={tone}><Status tone={tone}>{tone}</Status><Text>{text}</Text></Row>)}</Section>
   <Section title="Buttons" description="One primary button for the main step of a form or a decision."><div className="flex flex-wrap items-center gap-3">
    <Button variant="primary">Approve and run</Button><Button>Reject</Button><Button variant="ghost">Read</Button>
    <Button size="small">Acknowledge</Button><Button disabled>Not available</Button></div></Section>
   <Section title="Forms"><div className="grid gap-4 sm:grid-cols-2"><Field label="Search messages"><Input placeholder="timeout"/></Field>
    <Field label="Service"><Select><option>Payments</option><option>Users</option></Select></Field></div></Section>
   <Section title="Messages"><div className="space-y-3"><Notice>API unavailable. Retrying…</Notice><Notice tone="warning">There are newer logs for this alert.</Notice><Notice tone="neutral">The document was saved.</Notice></div></Section>
   <Section title="Text" meta="3 open"><p>Main text</p><Text>Quiet text for explanations</Text><p><Meta>12:30:05 · 124 ms</Meta></p><p><Code>forest-3567264cf451</Code></p></Section>
  </main>
 </div>
}
