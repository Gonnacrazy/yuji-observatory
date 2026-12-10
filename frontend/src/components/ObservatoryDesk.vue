<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CalendarDays, ChartNoAxesCombined, GitBranch, Search } from 'lucide-vue-next'
import Chart from './Chart.vue'
import EventGraph from './EventGraph.vue'
import EventSelection from './EventSelection.vue'
import TimePicker from './TimePicker.vue'
import { api, date, post, type Row } from '../api'
import { validWindow, type TimeWindow } from '../management'
import { eventThemes } from '../eventThemes'

const props = defineProps<{pinned:number[];hidden:number[];revision:number;connected:boolean;change:(mode:'add'|'remove',ids:number[])=>Promise<void>}>()
const emit = defineEmits<{open:[id:number];message:[text:string];changed:[]}>()
const tab = ref<'theme'|'compare'>('theme')
const compareMode = ref<'topic'|'event'>('topic')
const theme = ref('社会热点')
const term = ref('')
const selectedEvent = ref<Row|null>(null)
const choose = ref(false)
const window = ref<TimeWindow>({preset:'7'})
const result = ref<Row|null>(null)
const applied = ref<Row|null>(null)
const busy = ref(false)
const error = ref('')
const selectedChannels = ref<string[]>([])
const selectedSource = ref('')
const compareColors = ['#efb47c','#f09d9f','#beaeff','#6fc9a1','#73b9eb','#edcc6a','#d89bdd','#76d4cc','#aabfda']
let revision = 0

function requestScope() {
  return {window:window.value,theme:theme.value,q:term.value.trim(),
          event_id:tab.value==='compare'&&compareMode.value==='event'?selectedEvent.value?.id:null,
          include:props.pinned}
}
async function load(spec = requestScope()) {
  if (!props.connected || !validWindow(spec.window)) return
  if (tab.value==='compare' && compareMode.value==='event' && !spec.event_id) {
    revision++;result.value=null;applied.value=null;busy.value=false
    return
  }
  const seq=++revision
  busy.value=true;error.value=''
  try {
    const response=await post('/observatory/'+tab.value,spec)
    if (seq!==revision) return
    applied.value={...spec,event_title:spec.event_id?selectedEvent.value?.title:null}
    result.value=response
    if (tab.value==='compare') {
      selectedChannels.value=response.panels.filter((p:Row)=>p.total>0).map((p:Row)=>p.id)
      selectedSource.value=response.panels.find((p:Row)=>p.total>0)?.id||response.panels[0]?.id
    }
  } catch(e:any) { if(seq===revision)error.value=e.message }
  finally { if(seq===revision)busy.value=false }
}
function switchView(){
  result.value=null;applied.value=null;error.value=''
  void load()
}
watch([tab,compareMode],switchView)
watch([()=>props.connected,()=>props.revision],()=>load(applied.value as ReturnType<typeof requestScope> || requestScope()),{immediate:true})
onBeforeUnmount(()=>revision++)
const themeCatalog = (search:string,offset:number,window:TimeWindow) => post('/observatory/theme/events/page',{...applied.value,window,search,offset})
const allEvents = (search:string,offset:number,window:TimeWindow) => post('/observatory/theme/events/page',{window,theme:'',search,offset})

async function change(mode:'add'|'remove',ids:number[]) {
  if (mode==='remove') { await props.change(mode,ids);return }
  const include=[...new Set([...props.pinned,...ids])]
  const next=await post('/observatory/theme',{...applied.value,include})
  const returned=new Set(next.nodes.map((n:Row)=>n.event_id))
  if (ids.some(id=>!returned.has(id))) throw Error('部分事件已离开当前范围，请刷新后重选')
  await props.change(mode,ids)
  applied.value={...applied.value,include}
  result.value=next
}

function selectEvent(ids:number[], record?:Row) {
  selectedEvent.value=record || {id:ids[0],title:'#'+ids[0]}
  choose.value=false
  void load()
}

const activePanels = computed<Row[]>(()=>result.value?.panels||[])
const activeSource = computed(()=>activePanels.value.find(p=>p.id===selectedSource.value))
function channelColor(id:string){return compareColors[activePanels.value.findIndex(p=>p.id===id)%compareColors.length] || compareColors[0]}
function toggleChannel(id:string) {
  selectedChannels.value=selectedChannels.value.includes(id)?selectedChannels.value.filter(i=>i!==id):[...selectedChannels.value,id]
  selectedSource.value=id
}
const observed = computed(()=>activePanels.value.some(p=>selectedChannels.value.includes(p.id)&&p.values.some((v:number|null)=>v!==null)))
const chart = computed(()=>({
  animation:false,tooltip:{trigger:'axis',renderMode:'richText',backgroundColor:'#293637',borderColor:'#485a59',textStyle:{color:'#f1f7f4'}},
  grid:{left:44,right:22,top:12,bottom:45},
  xAxis:{type:'category',boundaryGap:false,data:(result.value?.buckets||[]).map((t:string)=>t.length===13?t.slice(5).replace('T',' ')+':00':t.length===10?t.slice(5):t),
    axisLabel:{color:'#485753',hideOverlap:true},axisLine:{lineStyle:{color:'#bccac3'}}},
  yAxis:{type:'value',minInterval:1,axisLabel:{color:'#485753'},splitLine:{lineStyle:{color:'#dadfdc',type:'dashed'}}},
  series:activePanels.value.filter(p=>selectedChannels.value.includes(p.id)).map(p=>({
    name:p.label,type:'line',data:p.values,connectNulls:false,showSymbol:p.values.filter((x:any)=>x!==null).length<36,
    symbolSize:6,itemStyle:{color:channelColor(p.id)},lineStyle:{color:channelColor(p.id),width:2.1}
  }))
}))
const byId = computed(()=>new Map((result.value?.nodes||[]).map((n:Row)=>[n.id,n])))
function duplicateName(id:string){return (byId.value.get(id) as Row|undefined)?.name || id}
function duplicateId(id:string){return (byId.value.get(id) as Row|undefined)?.event_id}
async function merge(edge:Row) {
  const a=duplicateId(edge.source),b=duplicateId(edge.target)
  if (!a||!b||!globalThis.confirm('确认两条记录描述同一事件，并将 #'+b+' 的材料归并至 #'+a+'？'))return
  try {
    await post('/events/'+b+'/merge',{target_event_id:a})
    emit('message','材料已归并到 #'+a);emit('changed')
    await load(applied.value as ReturnType<typeof requestScope>)
  } catch(e:any){emit('message',e.message)}
}
</script>

<template>
 <div class="observatory">
  <section class="panel research-controls">
  <div class="analysis-modes" aria-label="星图分析模式">
    <button :aria-pressed="tab==='theme'" @click="tab='theme'"><GitBranch :size="21"/><span><strong>主题星图</strong><small>查看同一主题里的事件关系</small></span></button>
    <button :aria-pressed="tab==='compare'" @click="tab='compare'"><ChartNoAxesCombined :size="21"/><span><strong>平台对比</strong><small>查看同一事件或主题的采样分布</small></span></button>
  </div>
  <form class="observatory-controls" @submit.prevent="load()">
    <div v-if="tab==='compare'" class="scope-switch" aria-label="对比对象">
      <button type="button" :aria-pressed="compareMode==='topic'" @click="compareMode='topic'">按主题</button>
      <button type="button" :aria-pressed="compareMode==='event'" @click="compareMode='event'">按事件</button>
    </div>
    <div v-if="tab==='theme'||compareMode==='topic'" class="theme-strip" aria-label="事件主题">
      <button v-for="name in [...Object.keys(eventThemes),'']" :key="name" type="button" :aria-pressed="theme===name" @click="theme=name;load()">
        <i :style="{background:eventThemes[name]||'#bccdca'}"/>{{name||'全部主题'}}
      </button>
    </div>
    <div class="scope-tools">
      <button v-if="tab==='compare'&&compareMode==='event'" type="button" class="button compare-event" @click="choose=true"><Search :size="16"/>{{selectedEvent?.title||'选择对比事件'}}</button>
      <label v-else class="term-filter"><span>细分议题</span><input v-model="term" maxlength="100" placeholder="输入关键词，例如 地铁停运" aria-label="细分议题"></label>
      <TimePicker v-model="window" :allow-all="tab==='theme'" label="时间跨度"/>
      <button class="button primary scope-apply" :disabled="busy||!validWindow(window)||(tab==='compare'&&compareMode==='event'&&!selectedEvent)"><CalendarDays :size="15"/>应用范围</button>
    </div>
    <p class="scope-note">{{tab==='theme'?'按事件首次发现时间筛选。':'优先使用材料发布时间，仅有日期或缺少发布时间时，采用来源首次采得时间。'}}</p>
  </form>
  </section>
  <div v-if="error" class="notice source-error">{{error}}</div>
  <div v-if="busy&&!result" class="panel empty">正在整理当前范围…</div>
  <section v-else-if="result && tab==='theme'" class="panel graph-full theme-result">
    <header class="panel-head"><div><h2>{{applied?.theme||'全部主题'}}<span v-if="applied?.q"> · {{applied.q}}</span></h2><p class="muted">范围内 {{result.scope_total}} 个事件 · 默认展示最多 44 个，可手动上图<span v-if="result.scope_total&&!result.links.length"> · 当前没有跨事件连线</span></p></div><span class="scope-period">{{applied?.window.preset==='all'?'全部时间':date(result.start,true)+' 至 '+date(result.end,true)}}</span></header>
    <EventGraph :graph="result" :pinned="pinned" :hidden="hidden" :change="change" :catalog="themeCatalog" :catalog-window="applied?.window" @open="emit('open',$event)" @message="emit('message',$event)"
      @remove="async id=>{try{await api('/graph/relations/'+id,{method:'DELETE'});await load(applied as any);emit('changed')}catch(e:any){emit('message',e.message)}}"/>
    <details v-if="result.duplicate_candidates?.length" :open="!result.links.length" class="duplicate-review">
      <summary>疑似重复事件 {{result.duplicate_candidates.length}} 组</summary>
      <article v-for="e in result.duplicate_candidates" :key="e.source+e.target">
        <button class="text-button" @click="emit('open',duplicateId(e.source))">{{duplicateName(e.source)}}</button>
        <button class="text-button" @click="emit('open',duplicateId(e.target))">{{duplicateName(e.target)}}</button>
        <small>共同线索 {{e.anchors?.join('、')}}</small>
        <button class="button compact" @click="merge(e)">确认是同一事件并归并</button>
      </article>
    </details>
  </section>
  <section v-else-if="result && tab==='compare'" class="panel compare-result">
    <header class="panel-head"><div><h2>{{applied?.event_title||applied?.theme||'全部主题'}}<span v-if="applied?.q&&!applied?.event_id"> · {{applied.q}}</span></h2><p class="muted">按来源统计本库去重材料。专题帖子、热榜和新闻采用各自的采样口径。</p></div><div class="compare-period"><span class="scope-period">{{date(result.start,true)}} 至 {{date(result.end,true)}}</span><button v-if="applied?.event_id" class="text-button" @click="emit('open',applied.event_id)">打开事件档案</button></div></header>
    <div class="compare-channels">
      <button v-for="p in activePanels" :key="p.id" class="compare-channel" type="button" :aria-pressed="selectedChannels.includes(p.id)" @click="toggleChannel(p.id)">
        <span><i :style="{background:channelColor(p.id)}"/>{{p.label}}</span><strong>{{p.total}}<small> 条</small></strong><small>{{p.kind}}</small>
        <em :class="{positive:p.total}">{{p.coverage}}</em>
      </button>
    </div>
    <Chart v-if="observed" :option="chart" />
    <div v-else class="empty compare-empty"><ChartNoAxesCombined :size="26"/><p>所选来源在当前时段没有可绘制的样本</p></div>
    <p class="compare-note">空档表示该时段缺少可用观测。零值表示平台有成功采集记录，该时段的入库样本未匹配当前选题。</p>
    <div v-if="activeSource" class="compare-source">
      <div><h3>{{activeSource.label}}</h3><span class="muted">时段内成功 {{activeSource.success}} 次 · 异常 {{activeSource.failed}} 次<span v-if="activeSource.archived"> · 同期归档 {{activeSource.archived}} 条</span></span></div>
      <a v-for="d in activeSource.examples" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer">{{d.title}}<small>{{date(d.stamp)}} · {{d.source_name}}<span v-if="d.rank"> · 榜位 #{{d.rank}}</span><span v-if="d.raw_heat"> · {{d.raw_heat}}</span></small></a>
      <p v-if="!activeSource.examples.length" class="muted">所选范围暂无可展示原文</p>
    </div>
  </section>
  <div v-else-if="tab==='compare'&&compareMode==='event' && !selectedEvent && !busy" class="panel empty"><p>选择一个事件开始对比</p><button class="button primary" @click="choose=true">选择事件</button></div>
  <EventSelection v-if="choose" mode="event" :plotted="[]" :limit="1" :busy="false" :catalog="allEvents" @close="choose=false" @apply="selectEvent"/>
 </div>
</template>

<style scoped>
.observatory { container-type:inline-size; }
.observatory .research-controls { display:grid; grid-template-columns:minmax(185px,23%) minmax(0,1fr); overflow:hidden; }
.research-controls .analysis-modes { display:grid; grid-template-columns:1fr; align-content:center; gap:5px; padding:12px; background:#17283e; border:0; }
.research-controls .analysis-modes button { position:relative; min-height:64px; gap:12px; border:0; border-radius:4px; color:#e1e8f2; background:transparent; }
.research-controls .analysis-modes button svg { flex-shrink:0; color:#aabbd3; }
.research-controls .analysis-modes button strong { font-family:"Songti SC","STSong","SimSun",serif; font-size:1.22rem; }
.research-controls .analysis-modes button small { display:block; color:#b4c1d4; font-size:.76rem; }
.research-controls .analysis-modes button[aria-pressed=true] { color:#fff; background:#30496c; box-shadow:inset 3px 0 #c99b72; }
.research-controls .analysis-modes button[aria-pressed=true] svg { color:#f1d7ba; }
.research-controls .analysis-modes button:focus-visible { outline:2px solid #fff; outline-offset:-2px; }
.research-controls .observatory-controls { min-width:0; padding:clamp(14px,2vw,26px); }
.observatory .theme-strip { gap:5px; }
.observatory .theme-strip button,.observatory .scope-switch button { background:transparent; border-color:#c5ced7; color:#37485d; }
.observatory .theme-strip button[aria-pressed=true],.observatory .scope-switch button[aria-pressed=true] { background:#e8eefc; border-color:#748dc2; color:#254887; }
.observatory .scope-tools { gap:10px; padding-top:13px; border-top:1px solid #d7dce1; }
.observatory .scope-note { font-size:.76rem; }
.observatory .scope-period { white-space:normal; }
@container (max-width:850px) {
 .observatory .research-controls { grid-template-columns:1fr; }
 .research-controls .analysis-modes { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
@container (max-width:500px) {
 .research-controls .analysis-modes { padding:7px; }
 .research-controls .analysis-modes button { padding:8px; min-height:44px; align-items:center; gap:7px; }
 .research-controls .analysis-modes button small { display:none; }
 .observatory .scope-tools > * { max-width:100%; }
 .observatory .scope-tools :deep(.time-inputs) { flex-wrap:wrap; }
 .observatory .scope-tools :deep(input) { max-width:100%; min-width:0; }
}
@media (prefers-reduced-motion:no-preference) {
 .research-controls .analysis-modes button { transition:background-color 180ms ease-out,box-shadow 180ms ease-out; }
}
</style>
