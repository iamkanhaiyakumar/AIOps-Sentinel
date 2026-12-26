import type {Metadata} from 'next'
import {Brand} from '@/components/brand'
import {ThemeToggle} from '@/components/theme-toggle'
import {Button} from '@/components/ui/button'
import {Card,Text} from '@/components/ui/section'
import {Status} from '@/components/ui/status'

export const metadata:Metadata={title:{absolute:'AIOps Sentinel · From alert to cause to repair'}}

const steps=[
 ['Notice','Every log is judged as it arrives. Failures and slow work open one alert per problem, not a hundred.'],
 ['Explain','Agents read the logs around the alert and name the most likely cause, with what supports it and what speaks against it.'],
 ['Advise','Answers are quotes from your own runbooks, each with its source. If the documents have no answer, it says so.'],
 ['Repair','An agent may propose an action. It runs only after a person approves it, and is undone if it did not help.'],
]

export default function Landing(){
 return <div className="mx-auto max-w-6xl px-5 pb-20">
  <header className="flex flex-wrap items-center gap-3 border-b py-5"><Brand/>
   <div className="ml-auto flex items-center gap-2"><ThemeToggle/><Button asChild size="small" className="hidden sm:inline-flex"><a href="/overview">Sign in</a></Button></div></header>
  <main>
   <div className="grid items-center gap-10 py-14 md:grid-cols-2 md:py-20">
    <div>
     <h1 className="text-4xl font-semibold tracking-tight sm:text-5xl">From alert to cause to repair</h1>
     <Text className="mt-5 text-lg">AIOps Sentinel watches the logs of your services, explains what went wrong and changes nothing without your approval.</Text>
     <div className="mt-8 flex flex-wrap gap-3">
      <Button asChild variant="primary"><a href="/overview?new">Create a workspace</a></Button>
      <Button asChild><a href="/overview">Sign in</a></Button></div>
    </div>
    <figure>
     <Card className="space-y-3">
      <div className="flex flex-wrap justify-between gap-2"><b>Users</b><Status tone="destructive">Slow work</Status></div>
      <p className="font-semibold">The most likely cause is a slow database in Users.</p>
      <Text>Work took 1951 ms, compared with 83 ms before. Of this, 1900 ms were spent in the database.</Text>
      <Text>“A scan of a large table suggests a missing index.” <small className="font-mono text-meta">slow-database · What to check</small></Text>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t pt-3"><span>Proposed action: Restore service</span><Status tone="warning">Waiting for approval</Status></div>
     </Card>
     <figcaption className="mt-2 text-meta text-muted-foreground">Shortened example of a report, from a simulated fault</figcaption>
    </figure>
   </div>
   <h2 className="text-2xl font-semibold">What happens when a service fails</h2>
   <ol className="mt-6 grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-4">
    {steps.map(([name,text])=><li key={name} className="border-t-2 border-primary pt-4"><h3 className="font-semibold">{name}</h3><Text className="mt-2">{text}</Text></li>)}
   </ol>
   <h2 className="mt-14 text-2xl font-semibold">Good to know</h2>
   <Text className="mt-3 max-w-3xl">This is a sandbox. The services and their faults are simulated, and it runs on your own computer. The agents follow rules and use no language model, so logs and documents stay on the server.</Text>
  </main>
 </div>
}
