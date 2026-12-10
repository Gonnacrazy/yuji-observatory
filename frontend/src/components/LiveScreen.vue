<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Activity, ArrowLeft, ArrowUpRight, Bot, CircleAlert, Maximize2, Minimize2, Pause, Play, RotateCcw } from 'lucide-vue-next'
import { api, post, date, number, type Row } from '../api'
import { themeColor } from '../eventThemes'
import Chart from './Chart.vue'
import TaskProgress from './TaskProgress.vue'

type Bucket = {id:number;time:string}
type Topic = {name:string;count:number;values:number[]}
type Situation = {
  time:string;start:string;end:string;step_hours:number;buckets:Bucket[];topics:Topic[];
  focus:{bucket:number|null;start:string;end:string;materials:number;events:number;sources:number;events_list:Row[];source_list:Row[];observations:Row[]}
  brief:Row|null;agent_available:boolean
}
const props = defineProps<{clock:Date;paused:boolean;fullscreen:boolean}>()
const emit = defineEmits<{close:[];pause:[];fullscreen:[];open:[id:number]}>()
const snapshot = ref<Situation|null>(null)
const hours = ref(24)
const theme = ref('')
const bucket = ref<number|null>(null)
const error = ref('')
const loading = ref(false)
const heading = ref<HTMLHeadingElement>()
const activeId = ref<number|null>(null)
const playing = ref(true)
const reducedMotion = ref(false)
const withinFocus = ref(false)
const storyFocused = ref(false)
const briefBusy = ref(false)
const briefError = ref('')
let media:MediaQueryList|undefined
let lastSlide = 0
let disposed = false

function motionChanged() { reducedMotion.value=media?.matches ?? false }
function chooseEvent(id:number) { activeId.value=id;lastSlide=Date.now() }
function togglePlayback() { playing.value=!playing.value;lastSlide=Date.now() }
let pending:AbortController|undefined
let nextRefresh = 0

async function load() {
  pending?.abort()
  const controller = new AbortController()
  pending=controller
  loading.value=true
  const query=new URLSearchParams({hours:String(hours.value),theme:theme.value})
  if(bucket.value!==null) query.set('bucket',String(bucket.value))
  try {
    const value=await api<Situation>('/observatory/situation?'+query,{signal:AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])})
    if(pending!==controller) return
    snapshot.value=value
    if(bucket.value!==null && value.focus.bucket===null) bucket.value=null
    error.value=''
  } catch (e) {
    if(pending===controller && !controller.signal.aborted)
      error.value=e instanceof Error ? e.message : '读取态势数据失败'
  } finally {
    if(pending===controller) {
      pending=undefined
      loading.value=false
      nextRefresh=Date.now()+(briefPending.value?4000:30000)
    }
  }
}
function setHours(value:number) {
  hours.value=value
  bucket.value=null
}
function selectBucket(value:number|null) { bucket.value=value===bucket.value ? null : value }
function refreshVisible() {
  if(!document.hidden && !props.paused && Date.now()>=nextRefresh && !pending) void load()
}
onMounted(()=>{
  heading.value?.focus({preventScroll:true})
  media=matchMedia('(prefers-reduced-motion: reduce)')
  motionChanged()
  media.addEventListener('change',motionChanged)
  lastSlide=Date.now()
  document.addEventListener('visibilitychange',refreshVisible)
  void load()
})
onUnmounted(()=>{
  disposed=true
  pending?.abort()
  media?.removeEventListener('change',motionChanged)
  document.removeEventListener('visibilitychange',refreshVisible)
})
watch(()=>props.clock,()=>{
  refreshVisible()
  if(document.hidden || props.paused || !playing.value || reducedMotion.value || withinFocus.value || storyFocused.value || observations.value.length<2 || Date.now()-lastSlide<12000) return
  const index=observations.value.findIndex(event=>event.id===focusEvent.value?.id)
  chooseEvent(observations.value[(index+1)%observations.value.length].id)
})
watch([hours,theme,bucket],()=>{ briefError.value='';activeId.value=null;lastSlide=Date.now();void load() })
watch(()=>props.paused,paused=>{
  if(!paused && !document.hidden) void load()
  else if(paused && pending) {
    pending.abort()
    pending=undefined
    loading.value=false
  }
})

const clockText=computed(()=>props.clock.toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}))
const focus = computed(()=>snapshot.value?.focus)
const topics = computed(()=>[...(snapshot.value?.topics||[])].sort((a,b)=>b.count-a.count))
const activeTopics = computed(()=>topics.value.filter(t=>theme.value ? t.name===theme.value : t.count>0))
const maxTopic = computed(()=>Math.max(1,...topics.value.map(t=>t.count)))
const total = computed(()=>topics.value.reduce((sum,t)=>sum+t.count,0))
const sourceRows = computed(()=>focus.value?.source_list || [])
const reportCount = computed(()=>sourceRows.value.filter(s=>s.checks>0).length)
const observations = computed<Row[]>(()=>focus.value?.observations||[])
const focusEvent = computed(()=>observations.value.find(event=>event.id===activeId.value)||observations.value[0])
const brief = computed(()=>snapshot.value?.brief)
const briefPending = computed(()=>['queued','running'].includes(brief.value?.status))
const canSubmit = computed(()=>snapshot.value?.agent_available && observations.value.length && !briefBusy.value && !briefPending.value)
async function generateBrief() {
  if(!canSubmit.value) return
  const scope={hours:hours.value,theme:theme.value,bucket:bucket.value}
  briefBusy.value=true
  briefError.value=''
  try {
    await post('/observatory/situation/brief',scope)
    if(!disposed) await load()
  } catch(e) {
    if(!disposed) briefError.value=e instanceof Error?e.message:'提交研判失败'
  } finally { briefBusy.value=false }
}
const peak = computed(()=>{
  const bins=snapshot.value?.buckets||[]
  return bins.reduce<{time:string;count:number}|null>((best,bin,index)=>{
    const count=activeTopics.value.reduce((sum,topic)=>sum+(topic.values[index]||0),0)
    return count>(best?.count||0)?{time:bin.time,count}:best
  },null)
})
const chart = computed(()=>{
  const bins=snapshot.value?.buckets||[]
  return {
    animation:false,
    aria:{enabled:true},
    tooltip:{trigger:'axis',axisPointer:{type:'shadow'},backgroundColor:'#172d42',borderColor:'#4d687b',textStyle:{color:'#e7f6fc'}},
    grid:{top:14,bottom:29,left:47,right:13},
    xAxis:{type:'category',data:bins.map(bin=>bin.time.slice(5,13).replace('T',' ')+':00'),
      axisTick:{show:false},axisLine:{lineStyle:{color:'#466075'}},axisLabel:{color:'#a8c1d1',hideOverlap:true}},
    yAxis:{type:'value',minInterval:1,axisLabel:{color:'#a8c1d1'},splitLine:{lineStyle:{color:'#2b4356',type:'dashed'}}},
    series:activeTopics.value.map(topic=>({
      name:topic.name,type:'bar',stack:'materials',barWidth:'66%',barMaxWidth:30,itemStyle:{color:themeColor(topic.name)},
      data:bins.map((bin,index)=>({value:topic.values[index]||0,bucket:bin.id,
        itemStyle:{opacity:bucket.value!==null&&bucket.value!==bin.id? .38 : .95}})),
    })),
  }
})
function openEvent(id:number) { emit('open',id) }
</script>

<template>
 <main class="live-screen situation-screen">
  <header class="live-masthead">
    <div class="live-title">
      <span class="live-mark"><Activity :size="25"/></span>
      <div><h1 ref="heading" tabindex="-1">舆情观测态势</h1>
        <p><i :class="{online:snapshot&&!error&&!paused}"/>{{paused?'已暂停自动刷新':error?'刷新异常':snapshot?'自动刷新':'正在连接'}}<span v-if="snapshot"> · 更新于 {{date(snapshot.time)}}</span></p>
      </div>
    </div>
    <time class="live-clock">{{clockText}} <small>北京时间</small></time>
    <div class="live-controls">
      <button :aria-pressed="paused" @click="emit('pause')"><Play v-if="paused" :size="16"/><Pause v-else :size="16"/>{{paused?'恢复刷新':'暂停刷新'}}</button>
      <button @click="emit('fullscreen')"><Minimize2 v-if="fullscreen" :size="16"/><Maximize2 v-else :size="16"/>{{fullscreen?'退出全屏':'全屏'}}</button>
      <button @click="emit('close')"><ArrowLeft :size="16"/>返回工作台</button>
    </div>
  </header>
  <div class="situation-tools">
    <div class="situation-period" aria-label="态势时段">
      <button v-for="item in [{id:24,label:'24 小时'},{id:72,label:'3 天'},{id:168,label:'7 天'}]" :key="item.id"
        :aria-pressed="hours===item.id" @click="setHours(item.id)">{{item.label}}</button>
    </div>
    <span v-if="snapshot" class="situation-range">{{date(snapshot.start)}} 至 {{date(snapshot.end)}} · 按入库时间</span>
    <button v-if="theme||bucket!==null" class="situation-clear" @click="theme='';bucket=null"><RotateCcw :size="15"/>清除筛选</button>
  </div>
  <p v-if="error" class="situation-error" role="status"><CircleAlert :size="16"/>{{error}} <button @click="load">重新读取</button></p>
  <p v-if="!snapshot && !error" class="live-empty" role="status">正在整理事件证据…</p>

  <template v-if="snapshot && focus">
    <dl class="live-metrics situation-metrics" aria-label="当前筛选范围的态势指标">
      <div><dt>重点事件</dt><dd>{{number(observations.length)}}</dd></div>
      <div><dt>样本涉及事件</dt><dd>{{number(focus.events)}}</dd></div>
      <div><dt>材料来源</dt><dd>{{number(focus.sources)}}</dd></div>
      <div><dt>入库材料</dt><dd>{{number(focus.materials)}}</dd></div>
    </dl>

    <div class="situation-grid" :aria-busy="loading">
      <section class="live-panel situation-topics">
        <header><h2>议题分布</h2><span>全时段</span></header>
        <button class="situation-topic" :aria-pressed="!theme" @click="theme=''"><span>全部议题</span><strong>{{number(total)}}</strong></button>
        <button v-for="topic in topics" :key="topic.name" class="situation-topic" :aria-pressed="theme===topic.name"
          @click="theme=theme===topic.name?'':topic.name">
          <span><i :style="{background:themeColor(topic.name)}"/>{{topic.name}}</span><strong>{{number(topic.count)}}</strong>
          <span class="topic-bar" aria-hidden="true"><i :style="{width:(topic.count/maxTopic*100)+'%',background:themeColor(topic.name)}"/></span>
        </button>
      </section>

      <section class="live-panel situation-insights" @pointerenter="withinFocus=true" @pointerleave="withinFocus=false"
        @focusin="storyFocused=true" @focusout="storyFocused=($event.currentTarget as HTMLElement).contains($event.relatedTarget as Node|null)">
        <header><h2>事件演化与证据</h2>
          <button v-if="observations.length>1 && !reducedMotion" class="situation-small-button" :aria-pressed="playing" @click="togglePlayback">
            <Pause v-if="playing" :size="14"/><Play v-else :size="14"/>{{playing?'暂停演示':'轮播重点'}}
          </button>
        </header>
        <p v-if="!focusEvent" class="live-empty">当前筛选范围暂无可整理的事件</p>
        <Transition name="insight-switch" mode="out-in">
          <article v-if="focusEvent" :key="focusEvent.id" class="insight-story">
            <div class="insight-lead">
              <span class="insight-category"><i :style="{background:themeColor(focusEvent.category)}"/>{{focusEvent.category}}</span>
              <h3>{{focusEvent.title}}</h3>
              <div class="insight-facts">
                <span>{{focusEvent.sources}} 个入库来源</span><span>{{focusEvent.change_count}} 项进展线索</span>
                <span v-if="focusEvent.claim_count">{{focusEvent.claim_count}} 个主张待核验</span>
              </div>
            </div>
            <ol class="insight-timeline" aria-label="证据时间线">
              <li v-for="stage in focusEvent.stages" :key="stage.id">
                <small>{{date(stage.stamp,false,stage.date_only)}} · {{stage.published?'原文时间':'观测时间'}}</small>
                <strong>{{stage.kind}}</strong>
                <p>{{stage.evidence[0]?.title || stage.title}}</p>
                <a v-for="item in stage.evidence" :key="item.id" :href="item.url" target="_blank" rel="noopener noreferrer">{{item.source_name}}<ArrowUpRight :size="12"/></a>
              </li>
            </ol>
            <div v-if="focusEvent.claims.length" class="insight-claims">
              <p v-for="claim in focusEvent.claims" :key="claim.id"><b>{{claim.status}}</b> {{claim.statement}}</p>
            </div>
            <div v-if="focusEvent.frames.length" class="insight-frames" aria-label="议题线索">
              <span v-for="frame in focusEvent.frames" :key="frame.label">{{frame.label}} <b>{{frame.count}}</b></span>
            </div>
            <footer>
              <span>程序整理 · 进展线索按标题归类</span>
              <button class="situation-small-button" @click="openEvent(focusEvent.id)">打开事件档案<ArrowUpRight :size="14"/></button>
            </footer>
          </article>
        </Transition>
        <div v-if="observations.length>1" class="insight-selector" aria-label="切换重点事件">
          <button v-for="(item,index) in observations" :key="item.id" :aria-pressed="focusEvent?.id===item.id"
            :aria-label="item.title" :title="item.title" @click="chooseEvent(item.id)">{{index+1}}</button>
        </div>
      </section>

      <section class="live-panel situation-brief">
        <header><h2><Bot :size="17"/>综合研判</h2><span>Agent</span></header>
        <div class="situation-brief-body">
          <button class="situation-small-button brief-trigger" :disabled="!canSubmit" @click="generateBrief">生成本时段简报</button>
          <p class="brief-policy">每日最多提交一次，每次选取最多 5 条证据。</p>
          <p v-if="briefError||brief?.error" class="situation-error" role="status">{{briefError||brief?.error}}</p>
          <TaskProgress v-if="brief && briefPending" :status="brief.status" title="按证据生成研判"/>
          <template v-else-if="brief?.content">
            <p class="brief-version">{{date(brief.created_at)}} · {{brief.tokens}} Token<span v-if="brief.estimated">（估算）</span><span v-if="!brief.current"> · 历史证据版本</span></p>
            <strong class="brief-summary">{{brief.content.summary}}</strong>
            <ol class="brief-findings">
              <li v-for="(finding,i) in brief.content.findings" :key="i">{{finding.text}} <small>［{{finding.evidence_ids.join('、')}}］</small></li>
            </ol>
            <details class="brief-evidence"><summary>核验线索与原文</summary>
              <p v-for="limit in brief.content.uncertainties" :key="limit">{{limit}}</p>
              <p v-for="action in brief.content.next_actions" :key="action">{{action}}</p>
              <a v-for="item in brief.content.evidence" :key="item.id" :href="item.url" target="_blank" rel="noopener noreferrer">［{{item.id}}］{{item.source_name}} · {{item.title}}</a>
            </details>
          </template>
          <p v-else class="brief-policy">{{snapshot.agent_available?'选定主题与时段后，生成一次带引用的研判。':'本时段暂无可展示的 Agent 结果。'}}</p>
        </div>
      </section>

      <details class="live-panel situation-pulse">
        <summary>入库趋势<span v-if="peak">峰值 {{number(peak.count)}} 条 · {{date(peak.time)}}</span></summary>
        <Chart :option="chart" @select="item=>item && selectBucket(item.bucket)" />
        <div class="situation-chart-tools">
          <label>定位时段<select :value="bucket??''" @change="selectBucket(($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null)">
            <option value="">整个时段</option>
            <option v-for="bin in snapshot.buckets" :key="bin.id" :value="bin.id">{{date(bin.time)}} 起</option>
          </select></label>
          <span>点击柱形可聚焦对应时段。</span>
        </div>
        <div class="situation-chart-legend" aria-label="入库趋势图例">
          <span v-for="item in activeTopics" :key="item.name"><i :style="{background:themeColor(item.name)}"/>{{item.name}}</span>
          <span v-if="!activeTopics.length">当前时段无入库材料</span>
        </div>
      </details>
      <section class="live-panel situation-sources">
        <header><h2>观测来源与巡查回执</h2><span>{{reportCount}} 个来源有巡查回执</span></header>
        <div class="situation-source-grid">
          <article v-for="source in sourceRows" :key="source.id">
            <strong>{{source.name}}</strong><b>{{number(source.materials)}} <small>条</small></b>
            <span v-if="source.checks" :class="{fault:source.success<source.checks}">成功 {{source.success}} 次 · 异常 {{source.checks-source.success}} 次</span>
            <span v-else>无常规巡查回执</span>
          </article>
          <p v-if="!sourceRows.length" class="live-empty">此时段没有来源记录</p>
        </div>
      </section>
    </div>
  </template>
 </main>
</template>
