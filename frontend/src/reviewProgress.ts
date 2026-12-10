export const reviewStages: Record<string,string> = {
  queued:'等待执行', loading:'读取预览锁定的材料', screening:'逐事件规则研判',
  evidence:'整理统计与代表性证据', model_queue:'等待可用模型执行位',
  model:'等待模型返回报告', validating:'校验报告与引用', saving:'保存研判结果',
}

export function reviewDetail(progress?: Record<string, any>) {
  if (!progress) return ''
  if (progress.stage==='screening') return `已研判 ${progress.done} / ${progress.total} 个事件`
  if (progress.stage==='model' && progress.samples) return `已准备 ${progress.samples} 条代表性证据，等待模型返回`
  return reviewStages[progress.stage] || ''
}

export const reviewMilestones = {
  assess: [
    { label:'读取材料', stages:['loading'] },
    { label:'逐事件研判', stages:['screening'] },
    { label:'保存结果', stages:['saving'] },
  ],
  report: [
    { label:'读取与研判', stages:['loading','screening'] },
    { label:'整理证据', stages:['evidence'] },
    { label:'等待模型', stages:['model_queue','model'] },
    { label:'校验与保存', stages:['validating'] },
  ],
}
