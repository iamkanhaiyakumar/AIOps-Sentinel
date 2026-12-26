import type {Metadata} from 'next'
import {Suspense} from 'react'
import {Explorer} from './view'

export const metadata:Metadata={title:'Logs'}
export default function Page(){return <Suspense><Explorer/></Suspense>}
