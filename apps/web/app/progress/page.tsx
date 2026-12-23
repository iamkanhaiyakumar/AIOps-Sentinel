import {notFound} from 'next/navigation'
import {Live} from './live'

export default function Page(){
 if(process.env.NODE_ENV!=='development')notFound()
 return <Live/>
}
