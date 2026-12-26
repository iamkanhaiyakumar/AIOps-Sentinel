import type {Metadata} from 'next'
import {ServiceMap} from './view'

export const metadata:Metadata={title:'Service map'}
export default function Page(){return <ServiceMap/>}
