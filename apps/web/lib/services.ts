import type {Tone} from '@/components/ui/status'

export const services=['Payments','Authentication','Users']
export const periods:[number,string][]=[[15,'Last 15 minutes'],[60,'Last hour'],[360,'Last 6 hours'],[1440,'Last 24 hours']]

export type State='healthy'|'problem'|'unknown'
export const states:Record<State,[Tone,string]>={healthy:['success','Healthy'],problem:['destructive','Problem'],unknown:['neutral','No data']}
