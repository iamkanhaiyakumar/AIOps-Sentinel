export type Step={text:string,state:'done'|'active'|'pending'}
export type Task={id:number,name:string,done:boolean,group:string}
export type Change={id:string,at:string,service:string,fault:boolean,failed:boolean,latency:number,
 calls:{name:string,process:string,ms:number}[]}
export type Progress={
 branch:string
 commits:{hash:string,at:number,title:string}[]
 files:{path:string,added:boolean}[]
 tasks:Task[]
 work:{title:string,updated:string,steps:Step[]}|null
 services:{name:string,up:boolean,ms:number}[]
 changes:Change[]
}
