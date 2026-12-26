import type {Metadata} from 'next'
import {Monitoring} from './view'

export const metadata:Metadata={title:'Monitoring'}
export default function Page(){return <Monitoring/>}
