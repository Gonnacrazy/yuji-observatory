<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { CircleStop, FileText, Pause, Play, Plus, ShieldCheck, Trash2 } from 'lucide-vue-next'
import { api, date, number, patch, post, type Row } from '../api'
import PatrolCollections from './PatrolCollections.vue'
import TaskProgress from './TaskProgress.vue'
import { reviewDetail, reviewMilestones } from '../reviewProgress'

const emit = defineEmits<{message:[text:string];open:[id:number]}>()
const data = ref<Row | null>(null), task = ref<Row | null>(null)
const tasks = ref<Row[]>([]), selected = ref<number | null>(null)
const ready = ref(false), busy = ref(false), showConfig = ref(false)
const form = ref({name:'',platforms:['xhs','wb','dy'],source_ids:[] as string[],
  interval_seconds:7200,max_items:10,keyword_mode:'any'})
const custom = ref('')
const reviewDialog = ref<HTMLDialogElement | null>(null)
const deleteDialog = ref<HTMLDialogElement | null>(null)
const deleteTarget = ref<Row | null>(null)
const deleteError = ref('')
const deleting = ref(false)
const reviewKind = ref<'assess'|'report'|null>(null)
const preview = ref<Row | null>(null), previewError = ref('')
const platforms: Record<string,string> = {xhs:'小红书',wb:'微博',dy:'抖音'}
const statuses: Record<string,string> = {
  waiting:'等待下一轮',queued:'等待执行',running:'执行中',pausing:'暂停中',paused:'已暂停',
  stopping:'正在停止',stopped:'已停止',deleting:'正在删除',cancelled:'已停止',completed:'已完成',partial:'部分完成',
  failed:'执行失败',empty:'无可用材料',
}
const words = computed(() => [...new Set(custom.value.split(/[,，、\n]/).map(s => s.trim()).filter(Boolean))])
const valid = computed(() => ready.value && Boolean(form.value.name.trim()) && words.value.length>0 &&
  words.value.length<=12 && words.value.every(w => w.length>=2 && w.length<=35) &&
  Number.isInteger(form.value.max_items) && form.value.max_items>=5 && form.value.max_items<=15)
const active = computed(() => data.value?.plan)
const current = computed(() => task.value?.current)
const assessment = computed(() => task.value?.assess_review)
const report = computed(() => task.value?.report_review?.report)
const reportState = computed(() => task.value?.report_review)
const reviewJobs = computed(() => [
  { kind:'assess' as const, name:'规则研判', record:assessment.value },
  { kind:'report' as const, name:'Agent 巡查报告', record:reportState.value },
].filter(job => job.record))
function currentMilestone(kind: keyof typeof reviewMilestones, stage: string) {
  return reviewMilestones[kind].findIndex(milestone => milestone.stages.includes(stage))
}
function reviewMessage(job: { kind:string; record?:Row }) {
  const record = job.record
  if (!record) return ''
  if (record.error) return record.error
  if (record.status==='completed' && record.counts) {
    return `本次提交 ${number(record.counts.events)} 个事件、${number(record.counts.matched)} 条材料`
  }
  return reviewDetail(record.progress) || (record.status==='running' ? '正在处理本次提交的材料' : '')
}
const citations = computed(() => new Map<number,string>((reportState.value?.citations || []).map((doc: Row) => [doc.id,doc.url])))
const currentSources = computed(() => {
  const p = current.value?.progress || {}
  return [p.active_source,platforms[p.active_platform],p.waiting_platform ? '等待采样空闲' : ''].filter(Boolean).join(' · ')
})
const roundCapture = computed(() => {
  const progress = current.value?.progress || {}
  const sources = [...Object.values<Row>(progress.public || {}),...Object.values<Row>(progress.social || {})]
  if (!sources.length) return ''
  const total = (field: string) => number(sources.reduce((sum,source) => sum + (source[field] || 0),0))
  const matched = sources.every(source => !source.fetched || typeof source.matched==='number')
  return `本轮已读取 ${total('fetched')} 条 · 新增入库 ${total('added')} 条` +
    (matched ? ` · 各来源命中合计 ${total('matched')} 条` : '')
})

let version = 0, previewVersion = 0
let loading = false
async function load(showError = false) {
  const request = ++version
  loading = true
  try {
    const [settings,groups] = await Promise.all([
      api('/patrol?include_latest=false'),api<Row[]>('/patrol/collections'),
    ])
    if (request !== version) return
    data.value = settings
    tasks.value = groups
    if (!ready.value) {
      const s = settings.settings
      const oldTopics = [...(s.custom_topics || []), ...s.topics.map((id:string) => settings.catalog[id]).filter(Boolean)]
      form.value = {name:(s.name || settings.plan?.name || oldTopics.map((item: Row) => item.name).join('、')).slice(0,80),
        platforms:s.platforms,source_ids:s.source_ids || [],interval_seconds:s.interval_seconds,
        max_items:s.max_items,keyword_mode:s.keyword_mode || 'any'}
      const priorTerms = form.value.keyword_mode === 'all' && s.keywords.length ? [] :
        oldTopics.flatMap((item: Row) => item.terms)
      custom.value = [...new Set<string>([...s.keywords,...priorTerms])].slice(0,12).join('，')
      ready.value = true
    }
    if (!groups.some(group => group.id===selected.value)) {
      selected.value = groups.find(group => group.id===settings.plan?.id)?.id ?? groups[0]?.id ?? null
    }
    if (!selected.value) {
      task.value = null
      return
    }
    const result = await api('/patrol/plans/'+selected.value)
    if (request === version) task.value = result
  } catch (e: any) {
    if (showError) emit('message',e.message)
  } finally {
    if (request === version) loading = false
  }
}

function changeTask() {
  task.value = null
  void load(true)
}

function useReference(event: Event) {
  const select = event.currentTarget as HTMLSelectElement
  form.value.name = select.value
  select.value = ''
}

async function save(start = false) {
  busy.value = true
  const conditions = {...form.value,name:form.value.name.trim(),keywords:words.value,enabled:!!active.value}
  try {
    if (start) {
      const created = await post('/patrol/plans',conditions)
      selected.value = created.plan_id
      task.value = null
      showConfig.value = false
    } else {
      await patch('/patrol',conditions)
    }
    await load(true)
    emit('message',start ? '自主巡查已启动' : '巡查条件已保存')
  } catch (e: any) {
    emit('message',e.message)
  } finally {
    busy.value = false
  }
}

async function changeSampling(action: 'pause'|'resume') {
  if (!task.value || task.value.stopped_at) return
  busy.value = true
  try {
    await post('/patrol/plans/'+task.value.id+'/sampling/'+action)
    await load(true)
  } catch (e: any) {
    emit('message',e.message)
  } finally {
    busy.value = false
  }
}

async function stopTask() {
  if (!task.value || task.value.stopped_at) return
  busy.value = true
  try {
    await post('/patrol/plans/'+task.value.id+'/stop')
    await load(true)
    emit('message','巡查任务已停止')
  } catch (e: any) {
    emit('message',e.message)
  } finally {
    busy.value = false
  }
}

async function openDeleteTask() {
  if (!task.value || task.value.delete_requested_at) return
  deleteTarget.value={id:task.value.id,name:task.value.name,active:!task.value.stopped_at}
  deleteError.value=''
  await nextTick()
  deleteDialog.value?.showModal()
}

async function deleteTask() {
  if (!deleteTarget.value || deleting.value) return
  deleting.value=true
  deleteError.value=''
  try {
    const result=await api('/patrol/plans/'+deleteTarget.value.id,{method:'DELETE'})
    deleteDialog.value?.close()
    await load(true)
    emit('message',result.status==='deleted' ? '巡查已删除' : '巡查正在停止并删除')
  } catch (e: any) {
    deleteError.value=e.message
  } finally {
    deleting.value=false
  }
}

async function openPreview(kind: 'assess'|'report') {
  if (!task.value?.can_review) return
  const pid = task.value.id
  const request = ++previewVersion
  reviewKind.value = kind
  preview.value = null
  previewError.value = ''
  await nextTick()
  reviewDialog.value?.showModal()
  try {
    const result = await post('/patrol/plans/'+pid+'/preview/'+kind)
    if (request === previewVersion) preview.value = result
  } catch (e: any) {
    if (request === previewVersion) previewError.value = e.message
  }
}

function closePreview() {
  previewVersion++
  reviewKind.value = null
}

async function submitReview() {
  if (!preview.value) return
  busy.value = true
  try {
    await post('/patrol/reviews/'+preview.value.id+'/submit')
    if (task.value) {
      const reviewKey = reviewKind.value==='assess' ? 'assess_review' : 'report_review'
      task.value = {...task.value,[reviewKey]:{...preview.value,status:'queued',progress:{stage:'queued'}}}
    }
    reviewDialog.value?.close()
    await load(true)
    emit('message','已提交本任务的累计材料')
  } catch (e: any) {
    previewError.value=e.message
  } finally {
    busy.value=false
  }
}

let timer: ReturnType<typeof setInterval>
onMounted(() => {
  void load(true)
  timer=setInterval(() => { if (!busy.value && !deleting.value && !loading) void load() },2000)
})
onUnmounted(() => { version++; previewVersion++; clearInterval(timer) })
</script>

<template>
  <section class="panel patrol-picker" aria-label="巡查任务">
    <label v-if="tasks.length">巡查任务
      <select v-model.number="selected" @change="changeTask">
        <option v-for="item in tasks" :key="item.id" :value="item.id">
          {{ item.name }} · {{ item.delete_requested_at ? '正在删除' : item.stopped_at ? '已停止' : item.paused_at ? '已暂停' : '进行中' }} · {{ date(item.created_at,true) }}
        </option>
      </select>
    </label>
    <p v-else class="muted">{{ ready ? '还没有巡查任务' : '正在读取巡查任务…' }}</p>
    <button v-if="tasks.length" type="button" class="button" :aria-expanded="showConfig" aria-controls="patrol-config"
      @click="showConfig=!showConfig"><Plus :size="16" />{{ showConfig ? '收起设置' : '新建巡查' }}</button>
  </section>

  <section v-if="ready && (showConfig || !tasks.length)" id="patrol-config" class="panel integration-form">
    <div class="panel-head"><h2>巡查条件</h2></div>
    <form class="integration-body" @submit.prevent="save()">
      <div class="form-grid">
        <label>巡查名称<input v-model="form.name" maxlength="80" placeholder="输入巡查名称" /></label>
        <label>名称参考
          <select value="" @change="useReference">
            <option value="" disabled>选择一个参考名称</option>
            <option v-for="(topic,key) in data?.catalog" :key="key" :value="topic.name">{{ topic.name }}</option>
          </select>
        </label>
      </div>
      <label>自定义检索词<input v-model="custom" placeholder="例如 食品召回，南区（最多 12 个词）"></label>
      <label class="checkbox-label"><input v-model="form.keyword_mode" type="checkbox" true-value="all" false-value="any">必须全部命中自定义检索词</label>
      <fieldset class="patrol-fieldset">
        <legend>社交平台采样</legend>
        <div class="patrol-options">
          <label v-for="(name,id) in platforms" :key="id" class="checkbox-label">
            <input v-model="form.platforms" type="checkbox" :value="id">{{ name }}
          </label>
        </div>
        <p class="muted">每轮使用一个检索词。平台须先有一次成功的专题采样。</p>
      </fieldset>
      <details class="patrol-source-picker">
        <summary>公开来源采集 · 已选 {{ form.source_ids.length }} 个</summary>
        <div class="patrol-options">
          <label v-for="source in data?.sources" :key="source.id" class="checkbox-label">
            <input v-model="form.source_ids" type="checkbox" :value="source.id">{{ source.name }}
          </label>
        </div>
      </details>
      <div class="form-grid">
        <label>巡查间隔<select v-model.number="form.interval_seconds">
          <option v-if="![3600,7200,21600].includes(form.interval_seconds)" :value="form.interval_seconds">{{ form.interval_seconds / 3600 }} 小时</option>
          <option :value="3600">每小时</option><option :value="7200">每 2 小时</option><option :value="21600">每 6 小时</option>
        </select></label>
        <label>每个平台采样上限<input v-model.number="form.max_items" type="number" min="5" max="15"></label>
      </div>
      <p v-if="active" class="muted">多项巡查按各自间隔排队采集。</p>
      <div class="agent-actions">
        <button class="button" :disabled="busy || !valid">保存条件</button>
        <button type="button" class="button primary" :disabled="busy || !valid" @click="save(true)">启动自主巡查</button>
      </div>
    </form>
  </section>

  <article v-if="task" class="patrol-task" aria-labelledby="patrol-task-name">
    <header class="patrol-task-status" :class="{'patrol-status-sticky':!task.stopped_at}" :data-phase="task.phase">
      <div class="patrol-status-main">
        <div class="patrol-status-title">
          <h2 id="patrol-task-name">{{ task.name }}</h2>
          <span class="patrol-state" :data-state="task.phase" role="status"><i />{{ statuses[task.phase] }}</span>
          <button v-if="!task.delete_requested_at" class="button compact patrol-task-delete" type="button"
            :disabled="busy || deleting" @click="openDeleteTask"><Trash2 :size="15" />删除巡查</button>
        </div>
        <p class="patrol-status-context">
          <span>{{ current ? '第 ' + current.round_number + ' 轮' : '首轮待开始' }}</span>
          <span v-if="task.phase==='waiting'">下轮 {{ date(task.next_run,true) }}</span>
          <span v-else-if="task.phase==='paused'">采集已暂停，可对已有材料研判和成报</span>
          <span v-else-if="currentSources">{{ currentSources }}</span>
          <span v-else-if="task.stopped_at">停止于 {{ date(task.stopped_at,true) }}<template v-if="task.can_review"> · 可使用已收录材料研判或成报</template></span>
        </p>
      </div>
      <div v-if="!task.stopped_at || task.can_review" class="patrol-task-actions">
        <template v-if="!task.stopped_at">
          <button v-if="task.phase==='paused'" class="button patrol-status-button" type="button" :disabled="busy"
            @click="changeSampling('resume')"><Play :size="16" />继续巡查</button>
          <button v-else class="button patrol-status-button" type="button" :disabled="busy || task.phase==='pausing'"
            @click="changeSampling('pause')"><Pause :size="16" />暂停巡查</button>
        </template>
        <button class="button patrol-status-button" type="button" :disabled="busy || !task.can_review || ['queued','running'].includes(assessment?.status)"
          @click="openPreview('assess')"><ShieldCheck :size="16" />立即研判</button>
        <button class="button patrol-report-button" type="button" :disabled="busy || !task.can_review || ['queued','running'].includes(reportState?.status)"
          @click="openPreview('report')"><FileText :size="16" />Agent 生成巡查舆情报告</button>
        <button v-if="!task.stopped_at" class="button patrol-status-button" type="button" :disabled="busy" @click="stopTask"><CircleStop :size="16" />立即停止</button>
      </div>
    </header>

    <div class="patrol-task-summary">
      <dl class="patrol-task-metrics">
        <div><dt>累计事件</dt><dd>{{ number(task.count.events) }} <small>个</small></dd></div>
        <div><dt>累计材料</dt><dd>{{ number(task.count.materials) }} <small>条</small></dd></div>
        <div><dt>巡查间隔</dt><dd>{{ task.interval / 3600 }} <small>小时</small></dd></div>
      </dl>
      <div v-if="reviewJobs.length" class="patrol-review-status" aria-label="研判与成报进度">
        <TaskProgress v-for="job in reviewJobs" :key="job.kind" :status="job.record?.status" :title="job.name"
          :detail="reviewMessage(job)" :value="job.record?.progress?.done" :total="job.record?.progress?.total"
          :show-track="job.record?.progress?.stage!=='model_queue'">
          <ol v-if="job.record?.status==='running' && job.record.progress?.stage" class="patrol-review-stages" aria-label="执行阶段">
            <li v-for="(milestone,index) in reviewMilestones[job.kind]" :key="milestone.label"
              :aria-current="index===currentMilestone(job.kind,job.record.progress.stage) ? 'step' : undefined"
              :class="{done:index<currentMilestone(job.kind,job.record.progress.stage)}">{{milestone.label}}</li>
          </ol>
        </TaskProgress>
      </div>
    </div>

    <section v-if="assessment?.screening" class="panel integration-form">
      <div class="panel-head"><h2>任务总体研判</h2><small>{{ date(assessment.created_at,true) }}</small></div>
      <div class="integration-body">
        <p>本次检查 {{ number(assessment.screening.events) }} 个事件、{{ number(assessment.screening.materials) }} 条材料。
          {{ assessment.screening.follow_up_events
            ? '有 ' + number(assessment.screening.follow_up_events) + ' 个事件出现公共秩序或暴力威胁线索，待核对原文。'
            : '现有材料未命中公共秩序风险或暴力威胁线索。' }}</p>
        <dl class="patrol-task-metrics">
          <div v-for="(label,kind) in data?.screening_dimensions" :key="kind">
            <dt>{{ label }}</dt><dd>{{ number(assessment.screening.by_kind[kind]) }} <small>个事件</small></dd>
          </div>
        </dl>
        <p class="muted">涉政议题记录材料讨论的主题。风险线索需要结合原文区分直接表述、转述和已证实的后果。</p>
      </div>
    </section>

    <PatrolCollections :key="task.id" :task-id="task.id" :running="!task.stopped_at"
      :event-count="task.count.events" :capture-summary="roundCapture"
      :assessment-id="assessment?.status==='completed' ? assessment.id : undefined"
      :dimensions="data?.screening_dimensions || {}"
      @open="emit('open',$event)" @message="emit('message',$event)" @removed="load()"/>

    <section v-if="report?.result" class="panel integration-form">
      <div class="panel-head"><h2>任务舆情报告</h2><small v-if="report?.tokens">{{ report.tokens }} Token</small></div>
      <div class="integration-body patrol-report">
        <template v-if="report?.result">
          <p class="muted">材料截至 {{ date(reportState.created_at,true) }}</p>
          <p v-if="report.result.patrol_summary" class="muted">
            汇总本任务 {{ number(report.result.patrol_summary.events) }} 个事件、{{ number(report.result.patrol_summary.materials) }} 条材料。
            正文引用来自 {{ number(report.result.patrol_summary.sampled_events) }} 个代表性事件。
          </p>
          <p>{{ report.result.summary }}</p>
          <ul>
            <li v-for="(finding,index) in report.result.findings" :key="index">{{ finding.text }}
              <template v-for="id in finding.evidence_ids" :key="id">
                <a v-if="citations.has(id)" :href="citations.get(id)" target="_blank" rel="noopener noreferrer">[{{ id }}]</a>
              </template>
            </li>
          </ul>
          <template v-if="report.result.uncertainties.length">
            <h3>证据缺口</h3><ul><li v-for="text in report.result.uncertainties" :key="text">{{ text }}</li></ul>
          </template>
          <template v-if="report.result.next_actions.length">
            <h3>后续建议</h3><ul><li v-for="text in report.result.next_actions" :key="text">{{ text }}</li></ul>
          </template>
        </template>
      </div>
    </section>

    <details v-if="task.recent.length" class="panel patrol-rounds">
      <summary>采集轮次记录</summary>
      <div class="patrol-round-list">
        <details v-for="round in task.recent" :key="round.id" class="patrol-round">
          <summary>第 {{ round.round_number }} 轮 <small>{{ date(round.created_at,true) }} · {{ statuses[round.status] }}</small></summary>
          <ul class="patrol-source-results">
            <li v-for="(source,id) in round.progress.public" :key="id">
              <strong>{{ source.source }}</strong><span>{{ source.error || ('读取 ' + source.fetched + ' 条 · 新增 ' + source.added + ' 条') }}</span>
              <small v-if="typeof source.matched==='number'">命中 {{ source.matched }} 条 · {{ source.matched_events }} 个事件</small>
            </li>
            <li v-for="(source,id) in round.progress.social" :key="id">
              <strong>{{ platforms[String(id)] }} · {{ source.keyword }}</strong>
              <span>{{ source.error || ('读取 ' + source.fetched + ' 条 · 新增 ' + source.added + ' 条') }}</span>
              <small v-if="typeof source.matched==='number'">命中 {{ source.matched }} 条 · {{ source.matched_events }} 个事件</small>
            </li>
          </ul>
          <p v-if="round.error" class="muted">{{ round.error }}</p>
        </details>
      </div>
    </details>
  </article>

  <dialog v-if="deleteTarget" ref="deleteDialog" class="patrol-preview" aria-labelledby="patrol-delete-title"
    @close="deleteTarget=null" @cancel="deleting && $event.preventDefault()">
    <div class="patrol-preview-inner">
      <h2 id="patrol-delete-title">删除「{{ deleteTarget.name }}」？</h2>
      <p>将永久删除这项巡查的轮次、事件集合和巡查报告。原始事件可继续在事件中心查看。</p>
      <p v-if="deleteTarget.active" class="muted">这项巡查会先停止采集，并取消后续轮次。</p>
      <p v-if="deleteError" class="source-error" role="alert">{{ deleteError }}</p>
      <div class="patrol-preview-actions">
        <button type="button" class="button" :disabled="deleting" @click="deleteDialog?.close()">取消</button>
        <button type="button" class="button patrol-confirm-delete" :disabled="deleting" @click="deleteTask">
          {{ deleting ? '正在提交…' : '确认删除' }}
        </button>
      </div>
    </div>
  </dialog>

  <dialog v-if="reviewKind" ref="reviewDialog" class="patrol-preview" aria-labelledby="patrol-preview-title" @close="closePreview">
    <div class="patrol-preview-inner">
      <h2 id="patrol-preview-title">任务累计材料</h2>
      <template v-if="preview">
        <p class="muted">{{ preview.name }} · 截至 {{ date(preview.created_at,true) }}</p>
        <dl class="patrol-preview-stats">
          <div><dt>累计事件</dt><dd>{{ number(preview.counts.events) }} 个</dd></div>
          <div><dt>累计匹配材料</dt><dd>{{ number(preview.counts.matched) }} 条</dd></div>
        </dl>
        <p class="muted">第 {{ preview.round_number }} 轮已处理 {{ preview.counts.sources_done }} / {{ preview.counts.sources_total }} 个来源，本轮新增 {{ preview.counts.added }} 条。</p>
        <p class="muted">{{ reviewKind==='assess'
          ? '确认后逐个检查任务事件，汇总涉政议题、公共秩序风险和暴力威胁线索。'
          : 'Agent 会使用全量统计和代表性证据，生成整项巡查的报告。' }}</p>
      </template>
      <p v-else-if="!previewError" class="muted" role="status">正在统计本任务的材料…</p>
      <p v-if="previewError" class="source-error" role="alert">{{ previewError }}</p>
      <div class="patrol-preview-actions">
        <button type="button" class="button" @click="reviewDialog?.close()">返回</button>
        <button type="button" class="button primary" :disabled="busy || !preview?.counts.events" @click="submitReview">
          {{ reviewKind==='assess' ? '确认研判' : '确认 Agent 成报' }}
        </button>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.patrol-review-status { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,265px),1fr)); gap:8px; }
.patrol-review-status :deep(.task-progress) { margin:0; }
.patrol-review-stages { display:flex; flex-wrap:wrap; gap:5px; margin:8px 0 0; padding:0; list-style:none; }
.patrol-review-stages li { border:1px solid #c8d0dd; border-radius:4px; color:#526176; padding:2px 6px; font-size:12px; }
.patrol-review-stages li.done { color:#315749; background:#e5eee8; border-color:#c3d9ce; }
.patrol-review-stages li[aria-current=step] { color:#264589; background:#e5edfc; border-color:#96add9; font-weight:650; }
.patrol-picker { display:flex; align-items:end; justify-content:space-between; gap:12px; padding:14px 18px; margin-bottom:16px; }
.patrol-picker label { flex:1; min-width:0; max-width:640px; }
.patrol-picker button { flex-shrink:0; }
.patrol-task { display:grid; gap:14px; }
.patrol-task > .panel { margin:0; }
.patrol-task-status { padding:16px 18px; border-radius:12px; background:#173b34; color:#f4faf1; display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px 16px; }
.patrol-status-sticky { position:sticky; top:8px; z-index:10; }
.patrol-task-status[data-phase="stopped"] { background:#334842; }
.patrol-status-main { min-width:0; }
.patrol-status-title, .patrol-status-context { display:flex; align-items:center; flex-wrap:wrap; gap:6px 10px; }
.patrol-status-title h2 { color:#f4faf1; font-size:1.32rem; overflow-wrap:anywhere; }
.patrol-status-context { font-size:.82rem; margin-top:5px; color:#d6e9df; }
.patrol-status-context span + span { padding-inline-start:10px; border-inline-start:1px solid #6b9387; }
.patrol-state { display:inline-flex; align-items:center; gap:6px; background:#d6eadc; color:#1d4133; border-radius:5px; padding:3px 8px; font-size:12px; font-weight:700; white-space:nowrap; }
.patrol-state i { width:7px; height:7px; background:#23755a; border-radius:50%; }
.patrol-state[data-state="paused"], .patrol-state[data-state="pausing"] { background:#f7e2bd; color:#64421c; }
.patrol-state[data-state="paused"] i, .patrol-state[data-state="pausing"] i { background:#915d29; }
.patrol-state[data-state="stopped"], .patrol-state[data-state="stopping"], .patrol-state[data-state="deleting"] { background:#e0e6e2; color:#364a41; }
.patrol-state[data-state="stopped"] i, .patrol-state[data-state="stopping"] i, .patrol-state[data-state="deleting"] i { background:#61716a; }
.patrol-status-title .patrol-task-delete { background:transparent; border-color:#9eada6; color:#ffe5de; min-height:32px; }
.patrol-status-title .patrol-task-delete:hover { background:#3d5149; color:#fff3ef; }
.patrol-preview-actions .patrol-confirm-delete { background:#9b382e; border-color:#9b382e; color:#fff; }
.patrol-preview-actions .patrol-confirm-delete:hover { background:#7d2a21; color:#fff; }
.patrol-task-actions, .patrol-preview-actions { display:flex; flex-wrap:wrap; gap:8px; }
.patrol-task-actions .patrol-status-button { background:transparent; color:#f4faf1; border-color:#8cae9e; }
.patrol-task-actions .patrol-status-button:hover { background:#2b574c; }
.patrol-task-actions .patrol-report-button { background:#e0f1e5; color:#163f32; border-color:#e0f1e5; }
.patrol-task-actions .patrol-report-button:hover { background:#f4f8ef; }
.patrol-task-actions .button:focus-visible { outline-color:#d0f2db; }
.patrol-task-summary { display:grid; gap:9px; padding:2px 0; }
.patrol-task-metrics { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:10px; margin:0; }
.patrol-task-metrics > div { border-bottom:1px solid var(--border); padding:8px 12px; }
.patrol-task-metrics dt { color:var(--muted); font-size:12px; }
.patrol-task-metrics dd { margin:3px 0 0; font-size:1.12rem; font-weight:700; font-variant-numeric:tabular-nums; }
.patrol-task-metrics small { font-size:.76rem; font-weight:500; }
.patrol-task-results { display:flex; flex-wrap:wrap; gap:6px 16px; padding:0 12px; }
.patrol-task-results p { display:flex; align-items:center; gap:6px; flex-wrap:wrap; font-size:.82rem; }
.patrol-task-results small { color:var(--muted); }
.patrol-fieldset { min-width:0; border:0; margin:0; padding:0; }
.patrol-fieldset legend { padding:0; font-weight:600; margin-bottom:6px; }
.patrol-fieldset .muted { margin-top:6px; }
.patrol-source-picker { padding:12px; background:#f1f4ee; border-radius:8px; }
.patrol-source-picker summary, .patrol-rounds summary { cursor:pointer; font-weight:600; }
.patrol-source-picker[open] summary { margin-bottom:10px; }
.patrol-rounds { padding:12px 18px; }
.patrol-round-list { display:grid; gap:3px; margin-top:8px; }
.patrol-round { padding:8px 0; border-top:1px solid var(--border); }
.patrol-round small { color:var(--muted); margin-inline-start:5px; }
.patrol-source-results { padding:0; list-style:none; }
.patrol-source-results li { display:flex; flex-wrap:wrap; gap:4px 14px; padding:7px 0; }
.patrol-source-results span { color:var(--muted); }
.patrol-report ul { padding-inline-start:1.25em; display:grid; gap:6px; }
.patrol-report a { margin-inline-start:5px; }
.patrol-preview { width:min(510px,calc(100% - 28px)); max-height:90dvh; margin:auto; border:1px solid var(--border); border-radius:12px; padding:0; background:var(--panel); color:var(--text); }
.patrol-preview::backdrop { background:#172d29a6; }
.patrol-preview-inner { padding:20px; display:grid; gap:12px; }
.patrol-preview-inner p { line-height:1.6; }
.patrol-preview-stats { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:10px; margin:0; }
.patrol-preview-stats > div { background:#edf2eb; padding:10px; border-radius:7px; }
.patrol-preview-stats dt { font-size:12px; color:var(--muted); }
.patrol-preview-stats dd { margin:3px 0 0; font-weight:700; font-variant-numeric:tabular-nums; }
.patrol-preview-actions { justify-content:end; }
@media (max-width:720px) {
  .patrol-picker { flex-wrap:wrap; padding:12px; }
  .patrol-picker label { flex-basis:230px; }
  .patrol-status-sticky { top:66px; }
  .patrol-task-status { padding:12px; }
  .patrol-task-actions { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; width:100%; }
  .patrol-task-actions .button { justify-content:center; padding-inline:8px; min-height:40px; }
  .patrol-task-actions .patrol-report-button { grid-column:1/-1; grid-row:2; }
  .patrol-task-status[data-phase="stopped"] .patrol-task-actions { display:flex; }
  .patrol-task-metrics > div { padding-inline:6px; }
}
</style>

<style scoped>
.panel.patrol-picker { padding:18px clamp(14px,2vw,26px); border-inline-start:4px solid #365da4; background:#f5f6f6; }
#patrol-config .panel-head,.patrol-task .panel-head { border-bottom:1px solid #c4cbd3; }
.patrol-task .patrol-task-status { padding:clamp(16px,2vw,28px); background:#192c44; border-radius:6px; border-top:2px solid #ba8c64; }
.patrol-task .patrol-task-status[data-phase="stopped"] { background:#344254; }
.patrol-task .patrol-status-title h2 { color:#fff; font:600 clamp(1.35rem,2vw,1.85rem)/1.3 "Songti SC","STSong","SimSun",serif; }
.patrol-task .patrol-status-context { color:#d3dfed; }
.patrol-task .patrol-task-actions .patrol-status-button { background:transparent; color:#eff3fa; border-color:#7789a0; }
.patrol-task .patrol-task-actions .patrol-status-button:hover:enabled { background:#334b6c; }
.patrol-task .patrol-task-actions .patrol-report-button { background:#e5edfc; color:#1d385b; border-color:#e5edfc; }
.patrol-task-summary > .patrol-task-metrics { gap:0; border:1px solid #c9d0d6; border-radius:5px; background:#faf9f6; }
.patrol-task-summary > .patrol-task-metrics > div { padding:13px clamp(10px,2vw,24px); border:0; }
.patrol-task-summary > .patrol-task-metrics > div + div { border-inline-start:1px solid #d4d9de; }
.patrol-task-summary > .patrol-task-metrics dd { color:#254774; font:600 clamp(1.6rem,3vw,2.35rem)/1.2 Georgia,"SimSun",serif; font-variant-numeric:tabular-nums; }
.patrol-task-summary > .patrol-task-metrics dd small { font:400 .76rem/1.4 sans-serif; color:#556478; }
#patrol-config .patrol-options { gap:6px; }
#patrol-config .patrol-options label { padding:4px 9px; border:1px solid #d4dbe1; border-radius:4px; }
#patrol-config .patrol-options label:has(:checked) { color:#264779; background:#e9effa; border-color:#96a8c9; }
@media (max-width:680px) {
 .patrol-task .patrol-status-sticky { position:static; }
 .panel.patrol-picker { flex-wrap:wrap; }
 .panel.patrol-picker label { flex-basis:100%; }
}
</style>
