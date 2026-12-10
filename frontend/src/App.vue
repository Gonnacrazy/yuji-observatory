<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { Activity, LayoutDashboard, Radio, Network, Bot, Settings, Search, RefreshCw, ChevronRight, ExternalLink, X, Plus, Bookmark, Clock, FileText, ShieldCheck, ArrowUpRight, Zap, Check, AlertTriangle, Maximize2, Send, Download, SlidersHorizontal, Eye, Link2, Pause, Play, CheckCircle2, Circle, Compass, Layers, FolderClock, Archive, Trash2 } from 'lucide-vue-next'
import DisplayRange from './components/DisplayRange.vue'
import BulkTool from './components/BulkTool.vue'
import ArchiveDesk from './components/ArchiveDesk.vue'
import RecordPager from './components/RecordPager.vue'
import HistoryDesk from './components/HistoryDesk.vue'
import CampaignDesk from './components/CampaignDesk.vue'
import LiveScreen from './components/LiveScreen.vue'
import TaskProgress from './components/TaskProgress.vue'
import ModelPoolSettings, { type ModelPool } from './components/ModelPoolSettings.vue'
import { manage } from './management'
import HomeOverview from './components/HomeOverview.vue'
import ObservatoryDesk from './components/ObservatoryDesk.vue'
import BriefingDesk from './components/BriefingDesk.vue'
import TrashPanel from './components/TrashPanel.vue'
import PatrolPanel from './components/PatrolPanel.vue'
import TimelineBoard from './components/TimelineBoard.vue'
import IntegrationsPanel from './components/IntegrationsPanel.vue'
import { api, post, patch, date, number, type Row } from './api'

const nav = [
  { id: 'dashboard', label: '监测总览', icon: LayoutDashboard },
  { id: 'events', label: '事件中心', icon: Compass },
  { id: 'graph', label: '关系星图', icon: Network },
  { id: 'sources', label: '数据来源', icon: Radio },
  { id: 'agents', label: '研判任务', icon: Bot },
  { id: 'platforms', label: '平台专题采样', icon: Radio },
  { id: 'patrol', label: '自主巡查', icon: Compass },
  { id: 'campaigns', label: '专项行动', icon: FolderClock },
  { id: 'opinion', label: '今日舆情', icon: Activity },
  { id: 'reports', label: '重点情报', icon: FileText },
  { id: 'messages', label: '手机会话', icon: Send },
]
const navGroups = [
  {title:'观察',ids:['dashboard','events','graph']},
  {title:'采集',ids:['sources','platforms','patrol','campaigns']},
  {title:'研判',ids:['opinion','reports','agents','messages']},
].map(group=>({...group,items:group.ids.map(id=>nav.find(entry=>entry.id===id)!)}))

const view = ref('dashboard')
const animateWorkspacePage = ref(false)
function savedStarIds(key:string) {
  try {
    const values=JSON.parse(localStorage.getItem(key)||'[]')
    return Array.isArray(values) ? [...new Set<number>(values.filter(v=>Number.isSafeInteger(v)&&v>0))] : []
  } catch { return [] }
}
const pinnedStars=ref(savedStarIds('yuji-star-pinned').slice(0,80))
const hiddenStars=ref(savedStarIds('yuji-star-hidden'))
const dashboard = ref<Row | null>(null)
const events = ref<Row[]>([])
const eventSection=ref('active'), taskSection=ref<'tasks'|'manual'>('tasks')
const settingsLoaded = ref(false)
const settingsLoading = ref(false)
const settingsError = ref('')
const settingsSaved = ref(false)
const activeTask = ref<Row | null>(null)
const collectTask = ref<Row | null>(null)
const collecting = computed(() => ['queued','running'].includes(collectTask.value?.status))
const collectSourceTotal = computed(() => collectTask.value?.steps?.find((step:Row) => step.source_total!=null)?.source_total)
const collectSourceDone = computed(() => collectTask.value?.steps?.filter((step:Row) => step.role==='采集器').length)
const collectDetail = computed(() => {
  const task=collectTask.value
  if (!task) return ''
  if (task.error) return task.error
  if (task.result?.message) return task.result.message
  if (typeof task.result?.added==='number') return '本轮新增 '+number(task.result.added)+' 条材料'
  const last = task.steps?.at(-1)?.message || ''
  return collectSourceTotal.value ? `已处理 ${collectSourceDone.value} / ${collectSourceTotal.value} 个来源 · ${last}` : last
})
const detail = ref<Row | null>(null)
const detailTab = ref('overview')
const relationForm = ref({source_event_id:0,target_event_id:0,relation:'回应',note:'',evidence_text:''})
const search = ref('')
const sourceQuery = ref('')
const category = ref('')
const onlyWatched = ref(false), eventPage=ref(0), eventTotal=ref<number|null>(null), revision=ref(0)
const shownEventPage = ref(0)
const eventPageSize = 25
let listRequest=0
async function changed(){revision.value++;await refresh()}
async function removeRecord(kind:'events'|'samples',record:Row,mode:'delete'|'archive'='delete'){
 await action(async()=>{
   if(!await manage(kind==='samples'?'documents':kind,mode,{preset:'all'},'active',record.id))return
   if(kind==='events'&&detail.value?.id===record.id)detail.value=null
   else if(detail.value)detail.value=await api('/events/'+detail.value.id)
   revision.value++
   notify(mode==='archive'?'事件已归档':'已永久删除')
 })
}
const busy = ref(false)
const connected = ref(false)
const offline = ref(false)
const initialLoading = ref(true)
const showSettings = ref(false)
const showImport = ref(false)
const showClaim = ref(false)
const showRegroup = ref(false)
const regroupMode = ref('split')
const regroupTitle = ref('')
const selectedDocuments = ref<number[]>([])
const mergeTarget = ref<number | null>(null)
const mergeCandidates = ref<Row[]>([])
const editingClaim = ref<number | null>(null)
const toast = ref('')
const clock = ref(new Date())
const fullscreen = ref(false)
const screenOpen = ref(location.hash==='#screen')
const screenPaused = ref(false)
let screenEntryId = ''
let screenTransition: ViewTransition | undefined
let refreshing = false
let mounted = false
const question = ref('')
const tokenInput = ref(sessionStorage.getItem('yuji-token') || '')
const settingsForm = ref({
  daily_budget: 100000, task_budget: 10000, collector_enabled: true,
  model_pool: { enabled: false, default_id: null, profiles: [] } as ModelPool,
})
watch(settingsForm, () => { settingsSaved.value = false }, { deep: true, flush: 'sync' })
const importForm = ref({ title: '', url: '', content: '', published_at: '', event_id: null as number | null })
const claimForm = ref({ statement: '', status: '待核验', note: '', evidence_ids: [] as number[] })
const statuses = ['待核验', '证据不足', '存在冲突', '有证据支持', '有证据反驳']
const categories = ['社会热点', '消费民生', '公共服务', '科技产业', '经济观察', '综合资讯']
let poll: ReturnType<typeof setInterval>
let timer: ReturnType<typeof setInterval>
let toastTimer: ReturnType<typeof setTimeout>
let searchTimer: ReturnType<typeof setTimeout>
const title = computed(() => nav.find(n => n.id === view.value)?.label || '监测总览')
const stats = computed(() => dashboard.value?.stats || {})
const sources = computed<Row[]>(() => dashboard.value?.sources || [])
const filteredSources = computed(() => {
  const words=sourceQuery.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if(!words.length) return sources.value
  return sources.value.filter(source=>{
    const fields=[source.name,source.id,source.url,source.category,sourceState(source),source.kind==='rss'?'RSS 订阅':'公开页面适配']
    const text=fields.join(' ').toLowerCase()
    return words.every(word=>text.includes(word))
  })
})
const budget = computed(() => dashboard.value?.budget || { used: 0, reserved: 0, daily_limit: 100000, configured: false })
const budgetPercent = computed(() => Math.min(100, (budget.value.used + budget.value.reserved) / budget.value.daily_limit * 100))
const displayTime = computed(() => clock.value.toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }))
const dateLabel = computed(() => clock.value.toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', weekday: 'short' }))
const currentResult = computed<Row | null>(() => {
  if (activeTask.value?.event_id === detail.value?.id && activeTask.value?.result) return activeTask.value.result
  return detail.value?.revisions?.find((r: Row) => r.kind !== 'followup' && !r.stale)?.content || null
})

function esc(s: string) { return s.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]!)) }
function notify(message: string) { toast.value = message; clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.value = '', 5500) }
async function action(fn: () => Promise<any>, message?: string) {
  if (offline.value) { notify('当前为离线快照，写操作暂不可用'); return }
  busy.value = true
  try { await fn(); if (message) notify(message); await refresh() } catch (e: any) { notify(e.message) } finally { busy.value = false }
}
async function setStarEvents(mode:'add'|'remove', ids:number[]) {
  const chosen=new Set(ids)
  let pinned=pinnedStars.value.filter(id=>!chosen.has(id))
  let hidden=hiddenStars.value.filter(id=>!chosen.has(id))
  if(mode==='add')pinned=[...pinned,...chosen]
  else hidden=[...hidden,...chosen]
  pinnedStars.value=pinned
  hiddenStars.value=hidden
  localStorage.setItem('yuji-star-pinned',JSON.stringify(pinned))
  localStorage.setItem('yuji-star-hidden',JSON.stringify(hidden))
  notify(mode==='add'?`已上图 ${ids.length} 个事件`:`已下图 ${ids.length} 个事件`)
}

async function refresh() {
  try {
    const include=pinnedStars.value.join(',')
    const data = await api('/dashboard'+(include?'?'+new URLSearchParams({include}):''))
    if(include!==pinnedStars.value.join(','))return
    dashboard.value = data; connected.value = true; offline.value = false
    localStorage.removeItem('yuji-dashboard-v1')
  } catch (e: any) {
    connected.value = false
    detail.value=null;events.value=[];eventTotal.value=null;activeTask.value=null
    let d=dashboard.value
    if(!d)try{const r=await fetch('/snapshot.json',{cache:'no-store',signal:AbortSignal.timeout(3000)});if(r.ok)d=(await r.json()).dashboard}catch{}
    if(d)dashboard.value={time:d.time,stats:d.stats,trend:d.trend,distribution:d.distribution,sources:d.sources,budget:d.budget}
    offline.value = !!dashboard.value
    if (initialLoading.value) notify(e.message)
  } finally { initialLoading.value = false }
  if (connected.value) {
    if (view.value === 'events') await loadEvents()
    if(detail.value){const id=detail.value.id;try{const fresh=await api('/events/'+id);if(detail.value?.id===id)detail.value=fresh}catch{if(detail.value?.id===id)detail.value=null}}
    if (collecting.value) {
      const current=collectTask.value
      const fresh=await api('/tasks/' + current?.id).catch(() => null)
      if (fresh && collectTask.value?.id===current?.id) collectTask.value=fresh
    }
    if (activeTask.value && ['queued', 'running'].includes(activeTask.value.status)) {
      activeTask.value = await api('/tasks/' + activeTask.value.id).catch(() => activeTask.value)
      if (activeTask.value && !['queued', 'running'].includes(activeTask.value.status) && detail.value) detail.value = await api('/events/' + detail.value.id)
    }
  }
}
async function loadEvents() {
  if (view.value!=='events' || eventSection.value!=='active') return
  if (!connected.value) {
    events.value=dashboard.value?.events || []
    eventTotal.value=null
    return
  }
  const request=++listRequest
  const params=new URLSearchParams({
    q:search.value.trim(), category:category.value, watched:String(onlyWatched.value),
    limit:String(eventPageSize), offset:String(eventPage.value*eventPageSize), with_total:'true',
  })
  try {
    const result=await api<{items:Row[];total:number}>('/events?'+params)
    if(request!==listRequest || !connected.value) return
    const lastPage=Math.max(0,Math.ceil(result.total/eventPageSize)-1)
    if(eventPage.value>lastPage) {
      eventPage.value=lastPage
      return
    }
    shownEventPage.value=eventPage.value
    eventTotal.value=result.total
    events.value=result.items
  } catch (e) {
    if(request!==listRequest) return
    eventPage.value=shownEventPage.value
    throw e
  }
}
function refreshEvents() { void loadEvents().catch((e:any)=>notify(e.message)) }
watch(eventPage,()=>{clearTimeout(searchTimer);refreshEvents()})
watch([search,category,onlyWatched],()=>{
  listRequest++
  clearTimeout(searchTimer)
  if(eventPage.value>0) eventPage.value=0
  else searchTimer=setTimeout(refreshEvents,250)
})
watch(eventSection,section=>{
  listRequest++
  if(section==='active') refreshEvents()
})
watch(view, async value => {
  animateWorkspacePage.value=true
  if (value === 'events') refreshEvents()
})

async function saveRelation() { await action(async () => {
  await post('/graph/relations', {source_event_id:relationForm.value.source_event_id,target_event_id:relationForm.value.target_event_id,relation:relationForm.value.relation,note:relationForm.value.note,evidence_ids:relationForm.value.evidence_text.split(',').map(x=>Number(x.trim())).filter(x=>x>0)})
}, '人工关系已保存，可点击关系查看证据') }

async function openEvent(id: number) {
  if (!connected.value && !screenOpen.value) { notify('离线快照仅提供概览，事件详情需要 Windows 后端在线'); return }
  try { detail.value = await api('/events/' + id); detailTab.value = 'overview'; activeTask.value = null } catch (e: any) { notify(e.message) }
}
async function collectSources(ids?: string[]) {
  await action(async () => {
    const task=await post('/collect',{source_ids:ids||null})
    collectTask.value={id:task.task_id,status:'queued'}
  })
}
async function toggleWatch(e: Row) {
  await action(async () => { await patch(`/events/${e.id}/watch`, { watched: !e.watched, interval: 1800 }); if (detail.value?.id === e.id) detail.value = await api('/events/' + e.id) }, e.watched ? '已取消关注' : '已关注，每30分钟检查本地增量')
}
async function runAgent(kind: string, q = '') {
  if (!detail.value) return
  await action(async () => {
    const t = await post(`/events/${detail.value!.id}/agent`, { kind, question: q })
    activeTask.value = await api('/tasks/' + t.task_id)
    detailTab.value = 'agent'; question.value = ''
  })
}
async function openSettings() {
  showSettings.value = true
  if (settingsLoading.value) return
  settingsLoaded.value = false
  settingsSaved.value = false
  settingsError.value = ''
  settingsLoading.value = true
  try {
    await loadSettings()
  } catch (e: any) {
    settingsError.value = e.message
  } finally {
    settingsLoading.value = false
  }
}
async function loadSettings() {
  const result = await api('/settings')
  if (!result.model_pool) throw new Error('Windows 后端需要更新后才能管理多组模型。')
  settingsForm.value = {
    daily_budget: result.budget.daily_limit, task_budget: result.budget.per_task_limit,
    collector_enabled: result.collector_enabled, model_pool: result.model_pool,
  }
  settingsLoaded.value = true
}
function closeSettings() {
  showSettings.value = false
  settingsLoaded.value = false
  settingsError.value = ''
  for (const profile of settingsForm.value.model_pool.profiles) profile.api_key = ''
}
async function connectToken() { sessionStorage.setItem('yuji-token', tokenInput.value); dashboard.value = null; await refresh(); if (connected.value) { notify('后端已连接'); await openSettings() } }
async function saveSettings() {
  settingsError.value = ''
  settingsSaved.value = false
  await action(async () => {
    try {
      await patch('/settings', settingsForm.value)
      for (const profile of settingsForm.value.model_pool.profiles) profile.api_key = ''
      await loadSettings()
      settingsSaved.value = true
    } catch (e: any) {
      settingsError.value = e.message
      throw e
    }
  })
}
function openImport(eventId?: number) { importForm.value = { title: '', url: '', content: '', published_at: '', event_id: eventId || null }; showImport.value = true }
async function importDocument() {
  await action(async () => {
    const r = await post('/import', { ...importForm.value, published_at: importForm.value.published_at || null })
    showImport.value = false
    notify(r.added ? '真实材料已入库' : '该材料已存在，未重复入库')
    if (detail.value) detail.value = await api('/events/' + detail.value.id)
    if (view.value === 'events') await loadEvents()
  })
}
function editClaim(claim?: Row) {
  editingClaim.value = claim?.id || null
  claimForm.value = claim ? { statement: claim.statement, status: claim.status, note: claim.note, evidence_ids: [...claim.evidence_ids] } : { statement: '', status: '待核验', note: '', evidence_ids: [] }
  showClaim.value = true
}
async function saveClaim() {
  await action(async () => {
    if (editingClaim.value) await patch('/claims/' + editingClaim.value, claimForm.value)
    else await post(`/events/${detail.value!.id}/claims`, claimForm.value)
    detail.value = await api('/events/' + detail.value!.id); showClaim.value = false
  }, '主张及核验历史已保存')
}
async function fetchBody(d: Row) { await action(async () => { const r = await post('/documents/' + d.id + '/fetch'); detail.value = await api('/events/' + detail.value!.id); notify(`已获取 ${number(r.characters)} 字正文，并保存内容版本`) }) }
async function openRegroup(mode: string) {
  regroupMode.value = mode; selectedDocuments.value = []; regroupTitle.value = ''; mergeTarget.value = null
  if (mode === 'merge') mergeCandidates.value = (await api<Row[]>('/events?limit=300')).filter(e => e.id !== detail.value!.id)
  showRegroup.value = true
}
async function saveRegroup() {
  await action(async () => {
    const eid = detail.value!.id
    const result = regroupMode.value === 'merge' ? await post(`/events/${eid}/merge`, { target_event_id: mergeTarget.value }) : await post(`/events/${eid}/split`, { title: regroupTitle.value, document_ids: selectedDocuments.value })
    activeTask.value = null; showRegroup.value = false
    detail.value = await api('/events/' + result.event_id); detailTab.value = 'evidence'
  }, '事件材料归属已更新，操作记录与历史版本已保留')
}
async function toggleSource(s: Row) { await action(() => patch('/sources/' + s.id, { enabled: !s.enabled, interval_seconds: s.interval_seconds }), s.enabled ? '已停用来源' : '已启用来源') }
function syncFullscreen() { fullscreen.value=!!document.fullscreenElement }
async function fullScreen() {
  try {
    if (fullscreen.value) await document.exitFullscreen()
    else await document.documentElement.requestFullscreen()
  } catch { notify('当前浏览器无法切换全屏，可继续查看大屏') }
}
function switchScreen(update:()=>void) {
  if (!document.startViewTransition || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    update()
    return
  }
  const root=document.documentElement
  screenTransition?.skipTransition()
  root.classList.add('screen-crossfade')
  const transition=document.startViewTransition(async()=>{
    update()
    await nextTick()
  })
  screenTransition=transition
  void transition.ready.catch(()=>{})
  function finish() {
    if(screenTransition!==transition) return
    screenTransition=undefined
    root.classList.remove('screen-crossfade')
  }
  void transition.finished.then(finish,finish)
}
function syncScreen() {
  const open=location.hash==='#screen'
  if(open===screenOpen.value) return
  switchScreen(open?()=>{screenOpen.value=true}:restoreWorkspace)
}
function openScreen() {
  screenEntryId=document.activeElement?.id || ''
  switchScreen(()=>{
    screenPaused.value=false
    screenOpen.value=true
    location.hash='screen'
    window.scrollTo(0,0)
  })
}
function closeScreen() {
  switchScreen(()=>{
    history.replaceState(history.state,'',location.pathname+location.search)
    restoreWorkspace()
  })
}
function restoreWorkspace() {
  animateWorkspacePage.value=false
  screenOpen.value=false
  screenPaused.value=false
  if (fullscreen.value) void document.exitFullscreen().catch(()=>{})
  window.scrollTo(0,0)
  void nextTick(()=>document.getElementById(screenEntryId)?.focus())
  void pollDashboard()
}
function toggleScreenPause() {
  screenPaused.value=!screenPaused.value
}
async function pollDashboard() {
  if (document.hidden || refreshing || screenOpen.value) return
  refreshing=true
  try { await refresh() }
  catch {}
  finally { refreshing=false }
}
function resumeVisible() {
  if (document.hidden) return
  clock.value=new Date()
  void pollDashboard()
}
function exportJson() { const value = detail.value || dashboard.value; const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' })); const a = document.createElement('a'); a.href = url; a.download = `舆迹-${detail.value ? '事件档案' : '监测概览'}-${new Date().toISOString().slice(0, 10)}.json`; a.click(); URL.revokeObjectURL(url) }
function sourceState(s: Row) { return !s.enabled ? '已停用' : s.status === 'error' ? '访问异常' : s.status === 'pending' ? '等待巡查' : s.stale ? '检查逾期' : s.content_stale ? '内容陈旧' : '连接正常' }
function kindLabel(s: string) { return ({ brief: '事件简报', question: '证据问答', verify: '争议复核', followup: '增量跟进', collect: '手动巡查', scheduled_collect: '定时巡查' } as Row)[s] || s }
function documentKind(s: string) { return ({ headline: '标题线索', excerpt: '来源摘要', fulltext: '已获正文', manual: '人工材料' } as Row)[s] || s }
onMounted(async () => {
  mounted=true
  document.addEventListener('fullscreenchange',syncFullscreen)
  document.addEventListener('visibilitychange',resumeVisible)
  window.addEventListener('hashchange',syncScreen)
  timer=setInterval(()=>{if(!document.hidden) clock.value=new Date()},1000)
  await pollDashboard()
  if(mounted) poll=setInterval(pollDashboard,5000)
})
onUnmounted(() => {
  mounted=false
  screenTransition?.skipTransition()
  clearInterval(poll);clearInterval(timer);clearTimeout(searchTimer);clearTimeout(toastTimer)
  document.removeEventListener('fullscreenchange',syncFullscreen)
  document.removeEventListener('visibilitychange',resumeVisible)
  window.removeEventListener('hashchange',syncScreen)
})
</script>

<template>
  <div class="app-shell" :class="{ 'screen-mode': fullscreen, 'workbench': !screenOpen }">
    <LiveScreen v-if="screenOpen" :clock="clock" :paused="screenPaused" :fullscreen="fullscreen"
      @close="closeScreen" @pause="toggleScreenPause" @fullscreen="fullScreen" @open="openEvent"/>
    <aside v-if="!screenOpen" class="sidebar">
      <a class="brand" href="#" aria-label="舆迹 · 监测总览" @click.prevent="view = 'dashboard'">
        <svg class="observatory-seal" viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <circle cx="24" cy="24" r="18" stroke="currentColor" stroke-width="1.2"/>
          <ellipse cx="24" cy="24" rx="10" ry="18" transform="rotate(35 24 24)" stroke="currentColor"/>
          <path d="M4 35C13 32 28 26 43 11M9 11c3 7 10 13 19 17" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>
          <circle cx="34.4" cy="19.1" r="2.9" fill="#e4ae7c" stroke="#172638" stroke-width="1.2"/>
        </svg>
        <span class="brand-name">舆迹<span>YUJI OBSERVATORY</span></span>
      </a>
      <nav aria-label="工作台导航"><section v-for="group in navGroups" :key="group.title" class="nav-group"><h2>{{group.title}}</h2><button v-for="n in group.items" :key="n.id" :title="n.label" :aria-label="n.label" :aria-current="view===n.id ? 'page' : undefined" :class="{ active: view === n.id }" @click="view = n.id"><component :is="n.icon" :size="18" /><span>{{ n.label }}</span><span v-if="n.id === 'events'" class="nav-count">{{ number(stats.events) }}</span><span v-if="n.id==='reports' && stats.intel_flags" class="nav-count">{{ stats.intel_flags }} 提示</span></button></section></nav>
      <div class="sidebar-bottom"><div class="budget-mini"><div><Zap :size="14" /><span>今日模型预算</span><span>{{ budgetPercent.toFixed(0) }}%</span></div><div class="progress-track"><i :style="{ width: budgetPercent + '%' }" /></div><small>{{ number(budget.used) }} / {{ number(budget.daily_limit) }} Token</small></div><button class="settings-nav" @click="openSettings"><Settings :size="18" />连接与模型设置</button><div class="backend-indicator"><span class="status-dot" :class="{ good: connected }" /><span>{{ connected ? 'Windows 后端在线' : offline ? '后端离线 · 快照模式' : '等待连接后端' }}</span><span class="version">v0.7</span></div></div>
    </aside>

    <div v-if="!screenOpen" class="main-shell" :data-view="view">
      <header class="topbar"><label class="mobile-switch"><span>工作台</span><select aria-label="切换工作台页面" v-model="view"><optgroup v-for="g in navGroups" :key="g.title" :label="g.title"><option v-for="n in g.items" :key="n.id" :value="n.id">{{n.label}}</option></optgroup></select></label><div class="breadcrumb">{{navGroups.find(g=>g.ids.includes(view))?.title}}<ChevronRight :size="13" /><span>{{ title }}</span></div><div class="topbar-right"><span class="local-time">{{ dateLabel }}<b>{{ displayTime }}</b></span><button id="open-screen-top" class="icon-button" title="打开动态大屏" aria-label="打开动态大屏" @click="openScreen"><Maximize2 :size="18" /></button><button class="icon-button top-settings" title="连接与模型设置" aria-label="打开连接与模型设置" @click="openSettings"><Settings :size="18"/></button></div></header>
      <main>
        <div :key="view" class="view-content" :class="{'page-motion':animateWorkspacePage}">
        <div v-if="offline" class="offline-banner"><AlertTriangle :size="16" />后端离线，正在展示 {{ date(dashboard?.time, true) }} 的快照。采集、问答与写操作暂停。<button @click="refresh">重新连接</button></div>
        <div v-if="!connected && !offline && !initialLoading" class="offline-banner"><AlertTriangle :size="16" />未连接 Windows 后端，请启动后端或填写访问令牌。<button @click="openSettings">连接设置</button></div>

        <div class="page-heading"><div><h1>{{ title }}<span v-if="view === 'dashboard'" class="live-label"><span class="status-dot" :class="{ good: connected && dashboard?.collector_enabled, paused: connected && !dashboard?.collector_enabled }" />{{ connected ? dashboard?.collector_enabled ? '持续巡查' : '定时采集已暂停' : '等待连接' }}</span></h1><p>{{ ({ dashboard: '查看当前范围内的热点事件、采集动态与待核验线索', events: '聚合事件材料，持续关注每一次变化', graph: '选定主题和时间看关系，也可比较不同平台的观测', sources: '透明记录来源可用性、内容新鲜度与采集结果', agents: '按需研判、证据核验与每一次任务的执行轨迹', platforms: '围绕重点事件限量采样，保留真实访问与登录状态', opinion:'查看当日热点、来源覆盖与舆情观察报告',patrol:'按关键词发现公开事件，核对影响与平台互动', campaigns:'长期跟进选题，按日归集材料，按需整理专项情报', reports: '核对公共影响和重大网安线索，选择需要提示和成报的事件', messages: '手机扫码绑定，发送舆论或情报即可获取报告' } as Row)[view] }}</p></div>
          <div class="heading-actions">
            <button v-if="view==='dashboard'" id="open-screen-home" class="button hero-screen-button" @click="openScreen"><Maximize2 :size="16"/>动态大屏</button>
            <span v-else-if="dashboard" class="last-updated">更新于 {{ date(dashboard.time) }}</span>
            <button v-if="view === 'dashboard' || view === 'sources'" class="button primary" aria-describedby="collect-description" :disabled="busy || collecting || !connected" @click="collectSources()"><RefreshCw :size="15" :class="{ spin: busy }" />立即巡查</button>
            <button v-if="view === 'events'" class="button primary" :disabled="!connected" @click="openImport()"><Plus :size="16" />补录材料</button>
          </div>
        </div>
        <p v-if="view === 'dashboard' || view === 'sources'" id="collect-description" class="collect-description">
          <Radio :size="15" aria-hidden="true" />
          <span>立即巡查会手动采集一轮已启用的公开来源。条数以当前列表为准，2 分钟内已尝试采集的来源会跳过。</span>
        </p>
        <TaskProgress v-if="collectTask && (view==='dashboard'||view==='sources')" :status="collectTask.status" title="手动巡查"
          :detail="collectDetail" :value="collectSourceDone" :total="collectSourceTotal"/>
        <DisplayRange v-if="['events','dashboard'].includes(view) && connected" @message="notify" @changed="eventPage=0;changed()"/>
        <HomeOverview v-if="view === 'dashboard'" :dashboard="dashboard" :connected="connected" :initial-loading="initialLoading"
          :revision="revision"
          :pinned="pinnedStars" :hidden="hiddenStars" :change="setStarEvents" :source-state="sourceState"
          @open="openEvent" @navigate="view = $event" />

        <template v-if="view === 'events'">
          <div class="desk-tabs record-tabs"><button :class="{active:eventSection==='active'}" @click="eventSection='active'">展示中的事件</button><button :class="{active:eventSection==='archives'}" @click="eventSection='archives'">归档库</button></div>
          <ArchiveDesk v-if="eventSection==='archives' && connected" :revision="revision" @changed="changed" @message="notify"/>
          <section v-if="eventSection==='active'" class="panel event-register record-ledger"><header class="record-head"><h2>事件索引</h2><span v-if="eventTotal!==null">{{number(eventTotal)}} 个匹配事件</span></header><div class="filter-bar"><div class="search-input"><Search :size="17" /><input v-model="search" placeholder="查标题、编号或材料正文" maxlength="100" aria-label="搜索事件" /></div><select v-model="category" aria-label="事件主题"><option value="">全部主题</option><option v-for="c in categories" :key="c">{{ c }}</option></select><button class="button" :aria-pressed="onlyWatched" :class="{ selected: onlyWatched }" @click="onlyWatched = !onlyWatched"><Bookmark :size="15" />仅看关注</button></div>
            <div v-if="eventSection==='active' && connected" class="event-tools"><BulkTool kind="events" action="archive" @changed="changed" @message="notify"/><BulkTool kind="events" action="delete" @changed="changed" @message="notify"/></div>
            <div class="table-scroll event-table"><table><thead><tr><th>事件 / 主题</th><th>材料 / 来源</th><th>最近新增</th><th>关注</th><th>操作</th></tr></thead><tbody><tr v-for="e in events" :key="e.id"><td><div class="record-ref"><span>{{ e.category }}</span><span>#{{ e.id }}</span></div><button class="event-title" @click="openEvent(e.id)">{{ e.title }}</button><div class="table-tags"><span v-for="k in (e.keywords || []).slice(0, 3)" :key="k">{{ k }}</span></div></td><td>{{ e.document_count }}<span class="muted"> 条 / {{ e.source_count }} 源</span></td><td class="muted nowrap">{{ date(e.last_seen) }}</td><td><button class="icon-button" :class="{ teal: e.watched }" :aria-pressed="Boolean(e.watched)" :title="e.watched ? '取消关注' : '关注事件'" @click="toggleWatch(e)"><Bookmark :size="17" :fill="e.watched ? 'currentColor' : 'none'" /></button></td><td><div class="row-actions"><button class="record-action archive" :disabled="busy||!connected" @click="removeRecord('events',e,'archive')"><Archive :size="17" aria-hidden="true"/>归档</button><button class="record-action delete" :disabled="!connected || busy" @click="removeRecord('events',e)"><Trash2 :size="17" aria-hidden="true"/>删除</button></div></td></tr></tbody></table><div v-if="!events.length" class="empty"><Search :size="30" /><p>没有符合条件的事件</p><small>调整筛选，或巡查来源后再查看</small></div></div><RecordPager v-if="eventTotal!==null" :page="shownEventPage" :total="eventTotal" :size="eventPageSize" :pending="eventPage!==shownEventPage"
              unit="个事件" label="展示中的事件分页" @change="eventPage=$event"/></section>
        </template>

        <ObservatoryDesk v-if="view==='graph'" :pinned="pinnedStars" :hidden="hiddenStars" :connected="connected"
          :revision="revision" :change="setStarEvents" @open="openEvent" @message="notify" @changed="changed"/>

        <template v-if="view === 'sources'"><section class="source-directory"><header class="record-head"><h2>来源目录</h2><span>{{number(sources.length)}} 个登记来源</span></header><div class="notice"><Eye :size="17" /><span>连接成功表示本次检查成功，不代表内容一定是最新。请同时查看源内发布时间；热榜通常不提供原始发布时间。</span></div><div class="panel filter-bar source-filter">
          <div class="search-input"><Search :size="17"/><input v-model="sourceQuery" type="search" maxlength="140"
                aria-label="查询数据来源" placeholder="查询名称、网址、类别或状态"></div>
          <span aria-live="polite" class="source-filter-count">显示 {{number(filteredSources.length)}} / {{number(sources.length)}} 个来源</span>
        </div>
        <div v-if="!filteredSources.length" class="panel empty">
          <Search :size="24"/><p>{{sourceQuery.trim()?'没有匹配的数据来源':'暂无数据来源'}}</p>
          <button v-if="sourceQuery.trim()" type="button" class="button compact" @click="sourceQuery=''">清除查询</button>
        </div>
        <div class="source-cards directory-grid"><article v-for="s in filteredSources" :key="s.id" class="panel source-card"><div class="source-card-heading"><span class="source-logo" :class="s.category === '权威回应' ? 'purple' : ''"><Radio v-if="s.category === '热点发现'" :size="21" /><ShieldCheck v-else-if="s.category === '权威回应'" :size="21" /><FileText v-else :size="21" /></span><div><small>{{ s.category }}</small><h2>{{ s.name }}</h2><small>{{ s.kind === 'rss' ? 'RSS 订阅' : '公开页面适配' }}</small></div><span class="state-pill" :class="{ healthy: s.status === 'healthy' && !s.stale && !s.content_stale && s.enabled, error: s.status === 'error' && s.enabled }">{{ sourceState(s) }}</span></div><div class="source-stat-grid"><div><small>累计材料</small><strong>{{ number(s.total) }}</strong></div><div><small>最近一轮新增</small><strong>{{ s.new_count }}</strong></div><div><small>实测成功率</small><strong>{{ s.success_rate == null ? '—' : s.success_rate + '%' }}</strong></div></div><dl class="source-meta"><div><dt>最近检查成功</dt><dd>{{ date(s.last_success) }}</dd></div><div><dt>源内最新发布时间</dt><dd :class="{ amber: s.content_age_hours > 48 }">{{ date(s.latest_published) }}<span v-if="s.content_age_hours > 48"> · 超过48小时</span></dd></div><div><dt>巡查间隔 / 耗时</dt><dd>{{ Math.round(s.interval_seconds / 60) }} 分钟 / {{ s.latency_ms }} ms</dd></div></dl><p v-if="s.error" class="source-error">{{ s.error }}</p><div class="source-card-footer"><a :href="s.url" target="_blank" rel="noopener noreferrer">查看来源<ExternalLink :size="12" /></a><button class="text-button" :disabled="busy || !connected" @click="toggleSource(s)"><Pause v-if="s.enabled" :size="13" /><Play v-else :size="13" />{{ s.enabled ? '停用' : '启用' }}</button><button class="button compact" :disabled="busy || collecting || !s.enabled || !connected" @click="collectSources([s.id])"><RefreshCw :size="13" />检查</button></div></article></div></section></template>

        <PatrolPanel v-if="view === 'patrol' && connected" @message="notify" @open="openEvent" />
        <CampaignDesk v-if="view === 'campaigns' && connected" @message="notify" />
        <div v-if="view === 'campaigns' && !connected" class="panel empty">连接 Windows 后端后查看专项行动。</div>
        <BriefingDesk v-if="['opinion','reports'].includes(view) && connected" :opinion="view==='opinion'" :key="view" @message="notify" @open="openEvent"/>
        <IntegrationsPanel v-if="['platforms','messages'].includes(view) && connected" :key="view" :mode="view" :revision="revision" @message="notify" @open="openEvent" @changed="changed"/>
        <TrashPanel v-if="['events','platforms'].includes(view) && connected" :revision="revision" @changed="changed" @message="notify"/>
        <details v-if="view === 'graph'" class="panel integration-form"><summary class="panel-head">添加人工关系</summary><form class="integration-body" @submit.prevent="saveRelation"><div class="form-grid"><label>起点事件ID<input v-model.number="relationForm.source_event_id" type="number" min="1" required /></label><label>终点事件ID<input v-model.number="relationForm.target_event_id" type="number" min="1" required /></label></div><div class="form-grid"><label>关系类型<input v-model="relationForm.relation" minlength="2" maxlength="40" required placeholder="回应 / 后续 / 引用" /></label><label>证据编号，以英文逗号分隔<input v-model="relationForm.evidence_text" required /></label></div><label>证据如何支持这条关系<textarea v-model="relationForm.note" minlength="8" maxlength="1200" required /></label><button type="submit" class="button primary" :disabled="busy">保存人工关系</button></form></details>
        <template v-if="view==='agents' && connected"><div class="desk-tabs"><button :class="{active:taskSection==='tasks'}" @click="taskSection='tasks'">最近任务</button><button :class="{active:taskSection==='manual'}" @click="taskSection='manual'">手动巡查 · 已完成</button></div><HistoryDesk :key="taskSection" :kind="taskSection" :revision="revision" @message="notify" @changed="changed" @open="openEvent"/></template>
        </div>
      </main>
    </div>

    <div v-if="detail" class="drawer-backdrop" @click.self="detail = null"><section class="event-drawer"><header class="drawer-header"><div><div class="eyebrow">事件 #{{ detail.id }}</div><h2>{{ detail.title }}</h2><p><span class="badge">{{ detail.category }}</span><span>{{ detail.documents.length }} 条材料</span><span>首次发现 {{ date(detail.first_seen) }}</span></p></div><button class="icon-button" title="关闭事件" @click="detail = null"><X :size="21" /></button></header><div class="drawer-toolbar"><button class="button" :class="{ selected: detail.watched }" :disabled="busy" @click="toggleWatch(detail)"><Bookmark :size="15" />{{ detail.watched ? '已关注 · 每30分钟跟进' : '关注事件' }}</button><button class="button" :disabled="busy" @click="runAgent('followup')"><RefreshCw :size="15" />检查增量</button><button class="button" @click="openImport(detail.id)"><Plus :size="15" />补充材料</button><button class="icon-button" title="导出事件档案" @click="exportJson"><Download :size="16" /></button></div><nav class="detail-tabs"><button v-for="t in [{ id: 'overview', label: '事件概览' }, { id: 'timeline', label: '发展白板' }, { id: 'evidence', label: '证据材料' }, { id: 'claims', label: '争议核验' }, { id: 'agent', label: 'Agent 研判' }, { id: 'history', label: '跟进与版本' }]" :key="t.id" :class="{ active: detailTab === t.id }" @click="detailTab = t.id">{{ t.label }}</button></nav><div class="drawer-content">
      <template v-if="detailTab === 'overview'"><div class="detail-callout"><ShieldCheck :size="21" /><div><strong>先查看证据，再形成结论</strong><p>当前档案基于本系统已采集材料，不代表互联网完整覆盖。标题、摘要和原文的证据能力不同。</p></div></div><h3>当前研判</h3><div v-if="currentResult" class="analysis-content"><span class="badge">{{ currentResult.mode === 'llm' ? currentResult.verified ? 'AI 分析 · 已独立复核' : 'AI 分析 · 待人工确认' : '程序证据索引 · 非 AI 判定' }}</span><p>{{ currentResult.summary }}</p><div v-for="(f, i) in currentResult.findings" :key="i" class="finding"><span>{{ f.text }}</span><button v-for="id in f.evidence_ids" :key="id" class="citation" @click="detailTab = 'evidence'">[{{ id }}]</button></div><div v-if="currentResult.uncertainties?.length" class="uncertainties"><strong>证据缺口与限制</strong><p v-for="u in currentResult.uncertainties" :key="u">{{ u }}</p></div></div><div v-else class="empty"><Bot :size="29" /><p>此事件尚未生成研判</p><small>{{ budget.configured ? '使用有限证据生成带引用的事件简报' : '未配置模型，仍可整理证据索引' }}</small><button class="button primary" :disabled="busy" @click="runAgent('brief')"><Bot :size="15" />{{ budget.configured ? '生成事件简报' : '整理证据索引' }}</button></div><h3>事件关键词</h3><div class="keyword-list"><span v-for="k in detail.keywords" :key="k">{{ k }}</span></div><h3>来源覆盖</h3><div class="coverage-list"><span v-for="s in [...new Set(detail.documents.map((d: Row) => d.source_name))]" :key="String(s)"><Radio :size="14" />{{ s }}</span></div></template>
      <TimelineBoard v-if="detailTab==='timeline'" :key="detail.id" :event="detail" />
      <template v-if="detailTab === 'evidence'"><div class="section-heading"><h3>来源与原始材料</h3><div class="regroup-actions"><button class="text-button" @click="openRegroup('split')">拆分材料</button><button class="text-button" @click="openRegroup('merge')">归并到其他事件</button></div></div><article v-for="d in detail.documents" :key="d.id" class="evidence-card"><div class="evidence-top"><span class="evidence-id">DOC / {{ d.id }}</span><span class="badge">{{ documentKind(d.content_kind) }}</span><span>{{ d.source_name }}</span></div><h3>{{ d.title }}</h3><p class="evidence-text">{{ d.content || '当前只有标题线索，不能据此确认事件细节。' }}</p><div class="evidence-meta"><span>发布 {{ date(d.published_at, false, d.date_only) }} · 入库 {{ date(d.collected_at) }}</span><a :href="d.url" target="_blank" rel="noopener noreferrer">原文<ExternalLink :size="13" /></a><button v-if="d.content_kind !== 'fulltext' && d.source_id !== 'manual'" class="text-button" :disabled="busy" @click="fetchBody(d)">尝试获取正文</button><button class="record-action delete" :disabled="busy" @click="removeRecord('samples',d)"><Trash2 :size="17" aria-hidden="true"/>删除材料</button></div></article></template>
      <template v-if="detailTab === 'claims'"><div class="section-heading"><h3>具体主张的核验记录</h3><button class="button primary compact" @click="editClaim()"><Plus :size="14" />新增主张</button></div><div class="notice"><ShieldCheck :size="16" />状态由人工维护；支持或反驳结论必须关联证据。模型分析不会静默覆盖人工判断。</div><article v-for="cl in detail.claims" :key="cl.id" class="evidence-card"><div class="evidence-top"><span class="state-pill" :class="{ healthy: cl.status === '有证据支持', error: cl.status === '存在冲突' }">{{ cl.status }}</span><span>人工核验 · {{ date(cl.updated_at) }}</span></div><h3>{{ cl.statement }}</h3><p>{{ cl.note || '暂无核验说明' }}</p><div class="evidence-meta"><span>关联证据 {{ cl.evidence_ids.map((id: number) => '[' + id + ']').join(' ') || '尚未关联' }}</span><span v-if="detail.research?.provenance?.[cl.id]?.documents"> · {{detail.research.provenance[cl.id].material_groups}} 组材料</span><button class="text-button" @click="editClaim(cl)">更新核验</button></div><p v-if="detail.research?.provenance?.[cl.id]?.grouped_for_review" class="notice">引用中包含同原文或相似报道，请按材料组核对出处。</p><details v-if="cl.history.length > 1"><summary>{{ cl.history.length }} 次状态记录</summary><p v-for="h in cl.history" :key="h.id" class="muted">{{ date(h.created_at) }} · {{ h.status }} · {{ h.note }}</p></details></article><div v-if="!detail.claims.length" class="empty"><ShieldCheck :size="30" /><p>尚未记录争议主张</p><small>核验具体说法，避免给整个事件简单贴真假标签</small></div></template>
      <template v-if="detailTab === 'agent'"><div class="agent-mode-banner"><Bot :size="23" /><div><strong>{{ budget.configured ? '按需研判模式' : '证据索引模式' }}</strong><p>{{ budget.configured ? '检索本地材料，限制上下文；争议复核增加一次独立检查。' : '配置模型后启用语义问答。当前仅整理真实材料，不生成真假判断。' }}</p></div><span>{{ number(budget.used) }} Token / 今日</span></div><div class="agent-actions"><button class="button" :disabled="busy" @click="runAgent('brief')"><FileText :size="15" />事件简报</button><button class="button" :disabled="busy" @click="runAgent('verify', '核对当前事件的证据支持关系、时间与争议，明确证据不足之处')"><ShieldCheck :size="15" />争议复核</button><button class="button" :disabled="busy" @click="runAgent('followup')"><RefreshCw :size="15" />增量检查 · 零 Token</button></div><div class="question-box"><textarea v-model="question" maxlength="800" placeholder="例如：现有材料确认了哪些事实？还缺少哪些证据？" aria-label="事件问题" /><div><span>仅检索当前事件材料 · 不执行开放网页搜索</span><button class="button primary compact" :disabled="busy || !question.trim()" @click="runAgent('question', question)"><Send :size="14" />提交问题</button></div></div><div v-if="activeTask && activeTask.event_id === detail.id" class="agent-execution"><TaskProgress :status="activeTask.status" title="研判执行记录" /><TransitionGroup name="step-pop"><div v-for="(s, i) in activeTask.steps" :key="i" class="execution-step"><CheckCircle2 v-if="s.status === 'done'" :size="16" /><AlertTriangle v-else-if="s.status === 'error'" :size="16" /><Circle v-else :size="16" /><div><strong>{{ s.role }}</strong><p>{{ s.message }}</p></div></div></TransitionGroup><p v-if="activeTask.error" class="source-error">{{ activeTask.error }}</p></div><div v-if="currentResult" class="analysis-content"><h3>结果<span class="badge">{{ currentResult.cached ? '缓存命中 · 零 Token' : currentResult.mode === 'llm' ? 'AI 分析' : currentResult.mode === 'incremental' ? '程序增量检查' : '程序证据索引' }}</span></h3><p>{{ currentResult.summary }}</p><div v-for="(f, i) in currentResult.findings" :key="i" class="finding">{{ f.text }}<button v-for="id in f.evidence_ids" :key="id" class="citation" @click="detailTab = 'evidence'">[{{ id }}]</button></div><div v-if="currentResult.uncertainties?.length" class="uncertainties"><strong>限制与证据缺口</strong><p v-for="u in currentResult.uncertainties" :key="u">{{ u }}</p></div><div v-if="currentResult.next_actions?.length" class="next-actions"><strong>建议跟进</strong><p v-for="a in currentResult.next_actions" :key="a">{{ a }}</p></div></div></template>
      <template v-if="detailTab === 'history'"><div class="notice"><RefreshCw :size="16" />跟进检查本地增量；来源由独立巡查任务刷新。没有新材料不等于事件没有新进展。</div><article v-for="change in detail.changes" :key="'change' + change.id" class="evidence-card"><div class="evidence-top"><span class="badge">材料归属调整</span><span>{{ date(change.created_at) }}</span></div><p>{{ change.note }}</p><button class="text-button" @click="openEvent(change.related_event_id)">查看关联事件 #{{ change.related_event_id }}</button></article><article v-for="r in detail.revisions" :key="r.id" class="evidence-card"><div class="evidence-top"><span class="badge">版本 {{ r.id }}</span><span v-if="r.stale" class="state-pill error">证据归属已变化 · 历史版本</span><span>{{ r.kind === 'followup' ? '增量跟进' : r.kind === 'analysis' ? 'AI 分析' : '证据索引' }}</span><span>{{ date(r.created_at, true) }}</span></div><h3>{{ r.content.summary }}</h3><p class="muted">当时累计 {{ r.document_count }} 条材料 · 本次关联 {{ r.evidence_ids.length }} 条</p><div v-for="delta in r.content.claim_changes||[]" :key="'claim'+delta.id" class="finding">核验状态更新 · {{delta.statement}} · {{delta.previous||'首次核验'}} → {{delta.status}}</div><div v-for="d in r.content.material_changes||[]" :key="'delta'+d.id" class="finding">{{d.kind}} · <a :href="d.url" target="_blank" rel="noopener noreferrer">{{d.title}}</a></div><div v-for="d in r.content.new_documents || []"  :key="d.id" class="finding">新增 [{{ d.id }}] {{ d.title }}</div><div v-if="r.content.source_health" class="coverage-list"><span v-for="s in r.content.source_health" :key="s.name">{{ s.name }} · {{ s.status === 'healthy' ? '最近检查成功' : '检查异常' }} · {{ date(s.last_success) }}</span></div></article><div v-if="!detail.revisions.length" class="empty"><Clock :size="30" /><p>还没有分析或跟进版本</p></div></template>
    </div></section></div>

    <div v-if="showSettings" class="modal-backdrop" @click.self="closeSettings">
      <section class="modal settings-modal" role="dialog" aria-modal="true" aria-labelledby="settings-title" @keydown.esc="closeSettings">
        <header>
          <h2 id="settings-title">连接与模型设置</h2>
          <button type="button" class="icon-button" aria-label="关闭设置" @click="closeSettings"><X :size="20" /></button>
        </header>
        <div class="modal-body">
          <div class="settings-connection">
            <label>后端 API 访问令牌<input v-model="tokenInput" type="password" placeholder="本地未设令牌可留空" autocomplete="off" /></label>
            <button type="button" class="button" :disabled="settingsLoading || busy" @click="connectToken"><Link2 :size="15" />保存令牌并重连</button>
          </div>
          <p v-if="settingsLoading" class="muted" role="status">正在读取模型配置…</p>
          <p v-if="settingsError" class="source-error" role="alert">{{ settingsError }}</p>
          <form v-if="settingsLoaded && connected && !settingsLoading" id="backend-settings" class="settings-form" @submit.prevent="saveSettings">
            <hr />
            <ModelPoolSettings v-model="settingsForm.model_pool" />
            <hr />
            <div class="settings-section">
              <h3>Token 预算</h3>
              <p class="muted">所有模型组共用额度。缓存命中和程序整理无需调用模型。</p>
              <div class="settings-budget">
                <label>每日 Token 上限<input v-model.number="settingsForm.daily_budget" type="number" required min="1000" max="10000000" /></label>
                <label>单任务 Token 上限<input v-model.number="settingsForm.task_budget" type="number" required min="1000" max="100000" /></label>
              </div>
            </div>
            <label class="checkbox-label"><input v-model="settingsForm.collector_enabled" type="checkbox" />启用后台定时采集</label>
          </form>
        </div>
        <footer v-if="settingsLoaded && connected && !settingsLoading" class="settings-footer">
          <span v-if="settingsSaved" class="settings-saved" role="status">已保存</span>
          <button type="submit" form="backend-settings" class="button primary" :disabled="busy">
            <Check :size="15" />{{ busy ? '保存中…' : '保存后端设置' }}
          </button>
        </footer>
      </section>
    </div>
    <div v-if="showImport" class="modal-backdrop" @click.self="showImport = false"><section class="modal"><header><h2>{{ importForm.event_id ? '补充当前事件材料' : '补录真实材料' }}</h2><button class="icon-button" @click="showImport = false"><X :size="20" /></button></header><form class="modal-body" @submit.prevent="importDocument"><label>材料标题<input v-model="importForm.title" minlength="4" maxlength="300" required placeholder="请输入原文标题" /></label><label>原文链接<input v-model="importForm.url" type="url" required placeholder="https://…" /></label><label>来源发布时间（选填，北京时间）<input v-model="importForm.published_at" type="datetime-local" /></label><label>正文或摘要<textarea v-model="importForm.content" rows="7" maxlength="50000" placeholder="粘贴材料内容，系统保留人工补录标识" /></label><div class="notice"><FileText :size="16" />补录链接不会被后台自动访问。请保留真实出处，勿将推断填写为原始材料。</div><button class="button primary" type="submit" :disabled="busy"><Plus :size="15" />保存材料</button></form></section></div>
    <div v-if="showRegroup" class="modal-backdrop" @click.self="showRegroup = false"><section class="modal"><header><h2>{{ regroupMode === 'split' ? '将部分材料另立事件' : '归并到其他事件' }}</h2><button class="icon-button" @click="showRegroup = false"><X :size="20" /></button></header><form class="modal-body" @submit.prevent="saveRegroup"><div class="notice"><Layers :size="16" />标题归并可能存在误差。人工调整材料归属，保留历史分析和操作记录；不删除原始证据。</div><template v-if="regroupMode === 'split'"><label>新事件名称<input v-model="regroupTitle" minlength="4" maxlength="300" required /></label><div class="evidence-picker"><label v-for="d in detail?.documents" :key="d.id" class="checkbox-label"><input v-model="selectedDocuments" type="checkbox" :value="d.id" /><span>[{{ d.id }}] {{ d.title }}</span></label></div><p class="muted">至少为原事件保留一条材料；被当前主张引用的材料需先调整关联。</p></template><label v-else>目标事件<select v-model.number="mergeTarget" required><option :value="null" disabled>选择要归入的事件</option><option v-for="e in mergeCandidates" :key="e.id" :value="e.id">#{{ e.id }} {{ e.title }}</option></select></label><button class="button primary" type="submit" :disabled="busy || (regroupMode === 'split' ? !selectedDocuments.length : !mergeTarget)"><Check :size="15" />保存材料归属</button></form></section></div>
    <div v-if="showClaim" class="modal-backdrop" @click.self="showClaim = false"><section class="modal"><header><h2>{{ editingClaim ? '更新核验记录' : '新增待核验主张' }}</h2><button class="icon-button" @click="showClaim = false"><X :size="20" /></button></header><form class="modal-body" @submit.prevent="saveClaim"><label>具体主张<textarea v-model="claimForm.statement" rows="3" minlength="4" maxlength="1000" required placeholder="将争议拆成一个可核对的具体说法" /></label><label>当前状态<select v-model="claimForm.status"><option v-for="s in statuses" :key="s">{{ s }}</option></select></label><label>核验说明<textarea v-model="claimForm.note" rows="3" maxlength="3000" /></label><label>关联证据（支持或反驳结论必选）</label><div class="evidence-picker"><label v-for="d in detail?.documents" :key="d.id" class="checkbox-label"><input v-model="claimForm.evidence_ids" type="checkbox" :value="d.id" /><span>[{{ d.id }}] {{ d.title }}</span></label></div><button class="button primary" :disabled="busy" type="submit"><ShieldCheck :size="15" />保存核验版本</button></form></section></div>
    <Transition name="toast"><div v-if="toast" class="toast-message"><Activity :size="16" />{{ toast }}<button class="icon-button" @click="toast = ''"><X :size="14" /></button></div></Transition>
  </div>
</template>
<style scoped>
.settings-modal { width: min(790px, 100%); max-height: min(92vh, 860px); }
.settings-modal .modal-body { gap: 14px; }
.settings-modal .muted { font-size: 12px; line-height: 1.65; }
.settings-connection { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: end; gap: 12px; }
.settings-form { display: grid; gap: 15px; }
.settings-section { display: grid; gap: 6px; }
.settings-budget { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.settings-footer { display: flex; align-items: center; justify-content: flex-end; gap: 10px; padding: 12px 25px; border-top: 1px solid var(--border); }
.settings-saved { margin-right: auto; font-size: 12px; color: var(--muted); }
@media (max-width: 580px) {
  .settings-modal { max-height: 95dvh; }
  .settings-connection, .settings-budget { grid-template-columns: minmax(0, 1fr); }
  .settings-connection .button { justify-self: start; }
  .settings-footer { padding-inline: 20px; }
}
</style>

<style src="./records.css"></style>
