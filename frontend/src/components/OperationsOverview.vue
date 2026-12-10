<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ChevronDown, CircleGauge, RefreshCw } from 'lucide-vue-next'
import { api, date, number, type Row } from '../api'
import { reviewDetail, reviewStages } from '../reviewProgress'
import Chart from './Chart.vue'
import RecordPager from './RecordPager.vue'

const props = defineProps<{revision:number}>()
const usageDays = ref(7)
const ledger = ref<Row | null>(null)
const feed = ref<Row | null>(null)
const moduleFilter = ref('')
const stateFilter = ref('all')
const page = ref(0)
const opened = ref('')
const usageError = ref('')
const activityError = ref('')
let usageRequest = 0, activityRequest = 0, busy = false
let timer: ReturnType<typeof setInterval>
const states:Record<string,string> = {
  queued:'排队中', running:'执行中', waiting:'等待执行', pending:'待处理', processing:'处理中',
  pausing:'暂停中', paused:'已暂停', stopping:'停止中', cancelled:'已取消', interrupted:'已中断',
  completed:'已完成', empty:'无可用材料', partial:'部分完成', failed:'失败',
  error:'失败', sent:'已发送', submitted:'已处理', delivered:'已送达', skipped:'已跳过',
}
const activeStates = new Set(['queued','running','waiting','pending','processing','pausing','stopping'])
const attentionStates = new Set(['failed','partial','interrupted','error','cancelled','paused'])
const points = computed<Row[]>(() => ledger.value?.points || [])
const used = computed(() => points.value.at(-1)?.total || 0)
const rangeTotal = computed(() => points.value.reduce((sum,day) => sum+day.total,0))
const dayLimit = computed(() => ledger.value?.daily_limit || 0)
const budgetPercent = computed(() => dayLimit.value ? used.value/dayLimit.value*100 : 0)
const tokenSeries = [
  {key:'input',name:'输入',color:'#3159b5'},
  {key:'output',name:'输出',color:'#88a5de'},
  {key:'removed',name:'已删除记录留存',color:'#a5734c'},
]
const chartOption = computed(() => ({
  animation:false, color:tokenSeries.map(series => series.color),
  grid:{ top:12, bottom:10, left:16, right:18, containLabel:true },
  tooltip:{trigger:'axis',axisPointer:{type:'shadow'},confine:true,valueFormatter:(value:number) => number(value)+' Token'},
  xAxis:{type:'category',data:points.value.map(day => day.day.slice(5)),axisTick:{show:false},
    axisLabel:{hideOverlap:true,color:'#536176'},axisLine:{lineStyle:{color:'#b3becd'}}},
  yAxis:{type:'value',min:0,minInterval:1,axisLabel:{color:'#536176'},
    splitLine:{lineStyle:{color:'#e0e4ea',type:'dashed'}}},
  series:tokenSeries.map(series => ({ name:series.name,type:'bar',stack:'tokens',barMaxWidth:24,
    data:points.value.map(day => day[series.key]) })),
}))
async function loadUsage() {
  const request = ++usageRequest
  try {
    const result = await api('/workbench/usage?days='+usageDays.value,{signal:AbortSignal.timeout(10000)})
    if (request===usageRequest) { ledger.value = result; usageError.value = '' }
  } catch {
    if (request===usageRequest) usageError.value = '暂时无法读取 Token 账本'
  }
}
async function loadActivity() {
  const request = ++activityRequest
  busy = true
  const query = new URLSearchParams({module:moduleFilter.value,status:stateFilter.value,page:String(page.value)})
  try {
    const result = await api('/workbench/activity?'+query,{signal:AbortSignal.timeout(10000)})
    if (request===activityRequest) { feed.value = result; activityError.value = '' }
  } catch {
    if (request===activityRequest) activityError.value = '暂时无法读取任务记录'
  } finally {
    if (request===activityRequest) busy = false
  }
}
function refresh() {
  void loadUsage()
  void loadActivity()
}
function selectDays(days:number) {
  if (days===usageDays.value) return
  usageDays.value = days
  ledger.value = null
  usageError.value = ''
  void loadUsage()
}
function selectFilter() {
  const alreadyFirst = page.value===0
  page.value = 0
  opened.value = ''
  if (alreadyFirst) void loadActivity()
}
watch(page,() => { opened.value=''; void loadActivity() })
watch(() => props.revision,refresh)
onMounted(() => {
  refresh()
  timer = setInterval(() => { if (!document.hidden && !busy) refresh() },5000)
})
onUnmounted(() => { clearInterval(timer); usageRequest++; activityRequest++ })
function rowKey(row:Row) { return row.module+'-'+row.kind+'-'+row.id }
const platforms:Record<string,string> = {xhs:'小红书',wb:'微博',dy:'抖音',wechat:'微信公众号'}
function metrics(row:Row) {
  const details = row.details
  const progress = details.progress || {}
  if (row.kind==='round') {
    const checked = [...Object.values<Row>(progress.public || {}),...Object.values<Row>(progress.social || {})]
    return [`第 ${details.round ?? '—'} 轮`, `已处理 ${checked.length} / ${details.sources_total} 个来源`,
      `入库新增 ${number(checked.reduce((sum,source) => sum+(source.added || 0),0))} 条`]
  }
  if (row.kind==='assess' || row.kind==='report') {
    return [`${number(details.events)} 个事件`,`${number(details.materials)} 条材料`]
  }
  if (row.kind==='sample') return [details.platform,`读取 ${number(details.captured)} 条`,`新增 ${number(details.added)} 条`,`重复 ${number(details.duplicates)} 条`]
  if (row.sources) return [`已记录 ${row.sources.length} 个来源`,`新增 ${number(details.added)} 条`]
  if (Array.isArray(details.sources)) return [`已记录 ${details.sources.length} 个来源`,`新增 ${number(details.added)} 条`]
  if (details.sources_total!=null) return [`已处理 ${details.sources_done} / ${details.sources_total} 个来源`]
  if (details.from || details.to) return [`${details.from || '最早材料'} 至 ${details.to || '最近材料'}`]
  return details.command ? [details.command] : []
}
function currentStage(row:Row) {
  const details = row.details
  if (row.kind==='round') {
    const progress = details.progress || {}
    return [progress.active_source, platforms[progress.active_platform], progress.waiting_platform ? '等待采样执行位' : ''].filter(Boolean).join(' · ')
  }
  if (details.sources_total!=null) return metrics(row).join(' · ')
  return reviewDetail(details.progress) || details.message || row.steps.findLast((step:Row) => step.role!=='模型路由')?.message || ''
}
function sourceRows(row:Row): Row[] {
  if (row.sources) return row.sources
  if (Array.isArray(row.details.sources)) return row.details.sources
  const progress = row.details.progress
  if (row.kind!=='round' || !progress) return []
  return [...Object.entries<Row>(progress.public || {}),...Object.entries<Row>(progress.social || {})]
    .map(([id,data]) => ({...data,source:data.source || platforms[id] || id}))
}
</script>

<template>
  <div class="operations-overview" aria-label="任务与模型消耗">
    <section class="panel operations-panel">
      <header class="panel-head operations-head">
        <h2><CircleGauge :size="18" aria-hidden="true"/>Token 消耗趋势</h2>
        <div class="ops-period" aria-label="消耗统计时段">
          <button v-for="days in [7,30]" :key="days" type="button" :aria-pressed="usageDays===days" @click="selectDays(days)">近 {{days}} 天</button>
        </div>
      </header>
      <p v-if="usageError" class="ops-empty" role="status">{{usageError}} <button class="text-button" @click="loadUsage">重试</button></p>
      <template v-if="ledger">
        <dl class="ops-totals">
          <div><dt>今日消耗</dt><dd>{{number(used)}} <small>Token</small></dd></div>
          <div><dt>今日预算用量</dt><dd>{{dayLimit ? budgetPercent.toFixed(1)+'%' : '未设上限'}} <small v-if="dayLimit">/ {{number(dayLimit)}} Token</small></dd></div>
          <div><dt>近 {{usageDays}} 天合计</dt><dd>{{number(rangeTotal)}} <small>Token</small></dd></div>
        </dl>
        <div class="ops-chart-labels"><span v-for="series in tokenSeries" :key="series.key"><i :style="{background:series.color}"/>{{series.name}}</span></div>
        <Chart class="ops-usage-chart" :option="chartOption" aria-hidden="true"/>
        <details class="ops-usage-data"><summary>每日明细 · 北京时间</summary><div class="ops-table-scroll">
          <table>
            <thead><tr><th>日期</th><th>输入</th><th>输出</th><th>留存</th><th>合计</th><th>其中含估算的任务用量</th></tr></thead>
            <tbody><tr v-for="day in [...points].reverse()" :key="day.day">
              <td>{{day.day}}</td><td>{{number(day.input)}}</td><td>{{number(day.output)}}</td><td>{{number(day.removed)}}</td><td><strong>{{number(day.total)}}</strong></td><td>{{number(day.estimated)}}</td>
            </tr></tbody>
          </table></div>
        </details>
        <p class="ops-note">按任务创建日归集。已删除任务只保留每日消耗合计。今日数据随任务结算更新。</p>
      </template>
      <p v-else-if="!usageError" class="ops-empty">正在读取用量…</p>
    </section>

    <section class="panel operations-panel">
      <header class="panel-head operations-head">
        <h2>各模块任务</h2><button class="icon-button" title="刷新任务列表" aria-label="刷新任务列表" @click="loadActivity"><RefreshCw :size="16"/></button>
      </header>
      <div class="ops-filter">
        <label>模块<select v-model="moduleFilter" @change="selectFilter"><option value="">全部模块</option>
          <option v-for="(label,id) in feed?.modules" :key="id" :value="id">{{label}}</option>
        </select></label>
        <label>状态<select v-model="stateFilter" @change="selectFilter"><option value="all">全部状态</option><option value="active">进行中与排队</option><option value="attention">暂停、部分完成与异常</option></select></label>
      </div>
      <p v-if="activityError" class="ops-empty" role="status">{{activityError}} <button class="text-button" @click="loadActivity">重试</button></p>
      <p v-else-if="!feed?.items.length" class="ops-empty">{{feed ? '该筛选下暂无任务' : '正在读取任务…'}}</p>
      <ul v-else class="ops-jobs">
        <li v-for="row in feed.items" :key="rowKey(row)">
          <button type="button" class="ops-job-button" :aria-expanded="opened===rowKey(row)" @click="opened=opened===rowKey(row)?'':rowKey(row)">
            <span class="ops-job-name"><small>{{feed.modules[row.module]}} · {{date(row.stamp)}}</small><strong>{{row.subject ? row.title+' · '+row.subject : row.title}}</strong>
              <small v-if="activeStates.has(row.state) && currentStage(row)">{{currentStage(row)}}</small>
            </span>
            <span class="ops-state" :class="{running:activeStates.has(row.state),attention:attentionStates.has(row.state)}">{{states[row.state] || row.state}}</span>
            <ChevronDown :size="15" aria-hidden="true"/>
          </button>
          <div v-if="opened===rowKey(row)" class="ops-job-details">
            <dl>
              <div><dt>记录编号</dt><dd>{{row.id}}</dd></div>
              <div><dt>提交／记录时间</dt><dd>{{date(row.stamp,true)}}</dd></div>
              <div v-if="row.finished"><dt>结束时间</dt><dd>{{date(row.finished,true)}}</dd></div>
              <div v-if="row.spent!=null"><dt>Token</dt><dd>{{number(row.spent)}}{{row.estimated?'（含估算）':''}}</dd></div>
              <div v-if="row.model"><dt>模型</dt><dd>{{row.model}}</dd></div>
            </dl>
            <p v-if="metrics(row).length">{{metrics(row).join(' · ')}}</p>
            <p v-if="row.error" class="ops-error">{{row.error}}</p>
            <p v-if="row.details.message || row.details.progress?.stage && activeStates.has(row.state)">{{currentStage(row)}}</p>
            <ul v-if="row.details.progress?.history?.length" aria-label="执行阶段记录">
              <li v-for="(stage,index) in row.details.progress.history" :key="index"><time>{{date(stage.at)}}</time> · {{reviewStages[stage.stage]}}</li>
            </ul>
            <ul v-if="row.steps.length">
              <li v-for="(step,index) in row.steps" :key="index"><time>{{date(step.time)}}</time> <strong>{{step.role}}</strong> · {{step.message}}</li>
            </ul>
            <ul v-else-if="sourceRows(row).length">
              <li v-for="(source,index) in sourceRows(row)" :key="index">{{source.source || source.source_id}}
                <span v-if="source.fetched!=null || source.checked!=null"> · 读取 {{source.fetched ?? source.checked}} 条</span>
                <span v-if="source.added!=null"> · 新增 {{source.added}} 条</span>
                <span v-if="source.note || source.error || source.message"> · {{source.note || source.error || source.message}}</span>
              </li>
            </ul>
          </div>
        </li>
      </ul>
      <RecordPager v-if="feed?.total" :page="feed.page" :total="feed.total" :size="feed.size" unit="条任务" label="各模块任务分页" @change="page=$event"/>
    </section>
  </div>
</template>

<style scoped>
.operations-overview { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.16fr); align-items:start; gap:16px; margin:20px 0; }
.operations-panel { min-width:0; }
.operations-head { gap:8px; flex-wrap:wrap; min-height:57px; }
.operations-head h2 { font:700 19px/1.4 var(--work-display); }
.operations-head h2 svg { color:var(--accent); }
.ops-period { display:flex; gap:3px; padding:3px; border:1px solid var(--border); border-radius:6px; background:var(--panel-raised); }
.ops-period button { min-height:33px; padding:4px 8px; font-size:12px; border-radius:4px; }
.ops-period button[aria-pressed=true] { background:var(--work-blue-wash); color:#233f7f; font-weight:650; }
.ops-totals { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); margin:0; padding:14px 16px; gap:8px; }
.ops-totals div { display:grid; gap:4px; align-content:start; }
.ops-totals dt,.ops-chart-labels,.ops-note,.ops-job-name small { color:var(--muted); font-size:12px; }
.ops-totals dd { margin:0; font-weight:700; font-size:clamp(17px,2vw,26px); font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.ops-totals dd small { display:block; font-weight:400; color:var(--muted); }
.ops-chart-labels { display:flex; gap:5px 14px; padding:0 16px; flex-wrap:wrap; }
.ops-chart-labels span { display:flex; align-items:center; gap:5px; }
.ops-chart-labels i { width:8px; height:8px; border-radius:2px; }
.ops-usage-chart { height:220px; }
.ops-usage-data { padding:0 16px; }
.ops-usage-data summary { padding:8px 0; cursor:pointer; color:var(--accent); }
.ops-table-scroll { overflow:auto; }
.ops-usage-data table { width:100%; font-size:12px; border-collapse:collapse; }
.ops-usage-data :is(th,td) { text-align:right; padding:6px; border-bottom:1px solid var(--border); white-space:nowrap; }
.ops-note { padding:8px 16px 13px; line-height:1.55; }
.ops-filter { display:flex; flex-wrap:wrap; gap:8px; padding:9px 14px; border-bottom:1px solid var(--border); }
.ops-filter label { gap:5px; flex:1 1 140px; font-size:12px; }
.ops-filter select { min-height:38px; padding-block:5px; }
.ops-jobs,.ops-job-details ul { list-style:none; padding:0; margin:0; }
.ops-jobs { max-height:415px; overflow:auto; }
.ops-jobs > li + li { border-top:1px solid var(--border); }
.ops-job-button { display:grid; width:100%; grid-template-columns:minmax(0,1fr) auto auto; gap:6px 9px; align-items:center; padding:8px 14px; text-align:left; }
.ops-job-button:hover,.ops-job-button[aria-expanded=true] { background:#edf1f7; }
.ops-job-button svg { transition:transform .16s; }
.ops-job-button[aria-expanded=true] svg { transform:rotate(180deg); }
.ops-job-name { display:grid; gap:4px; min-width:0; }
.ops-job-name strong,.ops-job-details { overflow-wrap:anywhere; }
.ops-state { padding:3px 6px; font-size:12px; border-radius:4px; background:#ebeee7; color:#425348; white-space:nowrap; }
.ops-state.running { background:#e7eefb; color:#274e98; }
.ops-state.attention { background:#f8ece0; color:#7c4626; }
.ops-job-details { padding:10px 14px 14px; background:#f7f8fa; font-size:13px; line-height:1.6; }
.ops-job-details dl { display:flex; flex-wrap:wrap; gap:4px 13px; margin:0 0 7px; }
.ops-job-details dt { font-size:12px; color:var(--muted); }
.ops-job-details dd { margin:0; }
.ops-job-details li { border-top:1px solid var(--border); padding-block:5px; }
.ops-job-details time { color:var(--muted); }
.ops-error { color:#8e3a30; }
.ops-empty { padding:16px; color:var(--muted); }
@media (max-width:1100px) { .operations-overview { grid-template-columns:minmax(0,1fr); } }
@media (prefers-reduced-motion:reduce) { .ops-job-button svg { transition:none; } }
</style>
