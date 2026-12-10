import { post } from './api'

export interface TimeWindow { preset:string; start?:string|null; end?:string|null }
export type Kind = 'events'|'tasks'|'manual'|'jobs'|'samples'|'documents'
export const units:Record<Kind,string>={events:'事件',tasks:'任务',manual:'已完成的手动巡查',jobs:'采样任务',samples:'采样材料',documents:'材料'}
export const options=[['all','全部时间'],['today','今天'],['3','3 天'],['7','一周'],['30','30 天'],['90','90 天'],['180','180 天'],['365','一年'],['custom','自定义']]
export function validWindow(w:TimeWindow){return w.preset!=='custom'||Boolean(w.start&&(!w.end||w.end>=w.start))}
export async function manage(kind:Kind,action:'delete'|'archive'|'restore',window:TimeWindow,section:string,recordId?:string|number){
 const spec={kind,action,window,section,record_id:recordId==null?undefined:String(recordId)}
 const p=await post('/manage/preview',spec)
 if(!p.count)throw Error('所选范围内没有符合条件的记录')
 if(p.busy)throw Error('范围内有运行中的任务，请待其结束，或缩小范围')
 const verb={delete:'永久删除',archive:'归档',restore:'恢复'}[action]
 const lines=[verb+' '+p.count+' 条'+units[kind]+'？']
 if(p.start){
  const end=new Date(Date.parse(p.end)-1+8*3600_000).toISOString().slice(0,16).replace('T',' ')
  lines.push('北京时间 '+p.start.slice(0,16).replace('T',' ')+' 至 '+end)
 }
 if(p.examples?.length)lines.push('命中示例 · '+p.examples.join(' / '))
 if(action==='delete'){
   if(kind==='events'||kind==='samples'||kind==='documents')lines.push('涉及材料 '+p.related.doc+' 条、任务 '+p.related.work+' 条、核验主张 '+p.related.cl+' 条、分析版本 '+p.related.rev+' 份、关系 '+p.related.rel+' 条、已成报告 '+p.related.rpt+' 份。')
   if(kind==='jobs')lines.push('已入库材料独立保留。')
   lines.push('删除后无法在平台恢复。')
 }else if(action==='archive')lines.push('归档后，只有手动恢复才会重新进入展示。')
 if(!globalThis.confirm(lines.join('\n')))return false
 const done=await post('/manage/apply',{...spec,anchor:p.anchor,signature:p.signature})
 if(done.cleanup_pending)globalThis.alert('平台记录已删除，仍有采样文件等待后台重试清理。')
 return true
}

