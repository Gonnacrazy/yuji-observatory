<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ExternalLink, GitBranch, Maximize, MinusCircle, PlusCircle, RotateCcw, Search } from 'lucide-vue-next'
import Chart from './Chart.vue'
import EventSelection from './EventSelection.vue'
import { constellation, type StarPoint } from '../constellation'
import { eventThemes, themeColor } from '../eventThemes'
import type { TimeWindow } from '../management'
import { date, type Row } from '../api'

interface Node extends StarPoint { name:string; latest_at:string; document_count:number }
const props = defineProps<{
  graph: Row
  compact?: boolean
  pinned: number[]
  hidden: number[]
  change: (mode:'add'|'remove', ids:number[])=>Promise<void>
  catalogWindow?: TimeWindow
  catalog?: (query:string,offset:number,window:TimeWindow)=>Promise<{items:Row[];total:number}>
}>()
const emit = defineEmits<{open:[id:number]; expand:[]; remove:[id:number]; message:[msg:string]}>()
const mode = ref<'add'|'remove'|null>(null)
const working = ref(false)
const chosenNodeId = ref('')
const chosenLinkKey = ref('')
const query = ref('')
const onlyReviewed = ref(false)
const hideIndependent = ref(false)
const reset = ref(0)
const locating = ref(false)
const dismissed = ref(false)
const limit = computed(()=>80-props.pinned.length)
const eligible = computed<Node[]>(() => {
  const nodes:Node[]=(props.graph.nodes || []).filter((n:Node) => !props.hidden.includes(n.event_id))
  return props.compact ? nodes.slice(0,24) : nodes
})
const eligibleIds = computed(()=>new Set(eligible.value.map(n=>n.id)))
const edgeKey = (e:Row) => String(e.relation_id || [e.source,e.target].sort().join('/'))
const edges = computed<Row[]>(() => (props.graph.links || []).filter((e:Row) =>
  eligibleIds.value.has(e.source) && eligibleIds.value.has(e.target) && (!onlyReviewed.value || e.status==='reviewed')))
const linked = computed(()=>new Set(edges.value.flatMap(e=>[e.source,e.target])))
const visible = computed(()=>hideIndependent.value
  ? eligible.value.filter(n=>linked.value.has(n.id)||props.pinned.includes(n.event_id))
  : eligible.value)
const byId = computed(() => new Map(visible.value.map(n => [n.id,n])))
const title = (id:string) => byId.value.get(id)?.name || id
const plotKey = computed(()=>[reset.value,visible.value.map(n=>n.id).join(','),edges.value.map(edgeKey).join(',')].join('|'))
const alternate = computed(()=>new Set(edges.value.map(e=>e.target)))
const spotlight = computed(()=>new Set(visible.value.filter(n=>!linked.value.has(n.id)).slice(0,5).map(n=>n.id)))
const placement = computed(()=>constellation(visible.value,edges.value.map(e=>({source:e.source,target:e.target}))))
const chosenNode = computed(()=>byId.value.get(chosenNodeId.value))
const chosenLink = computed(()=>edges.value.find(e=>edgeKey(e)===chosenLinkKey.value))
const neighbors = computed(()=>edges.value.filter(e=>e.source===chosenNodeId.value||e.target===chosenNodeId.value))
const matching = computed(()=>visible.value.filter(n=>n.name.toLowerCase().includes(query.value.trim().toLowerCase())||('#'+n.event_id).includes(query.value.trim())))
const selectedGraphIndex = computed(()=>{
  if (props.compact || dismissed.value) return
  const index=visible.value.findIndex(n=>n.id===chosenNodeId.value)
  return index<0 ? undefined : index
})
const visibleThemes = computed(()=>{
  const themes=new Set(visible.value.map(n=>Object.hasOwn(eventThemes,n.category)?n.category:'综合资讯'))
  return Object.keys(eventThemes).filter(theme=>themes.has(theme))
})
const relationColors = {candidate:'#f0aaff',reviewed:'#52f3b8'}

watch(visible,()=>{ if(!chosenNode.value) chosenNodeId.value='' })
watch(edges,()=>{ if(!chosenLink.value) chosenLinkKey.value='' })

const safe = (value:unknown) => String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]!))
const option = computed(() => ({
  backgroundColor:'transparent',
  animation:false,
  tooltip:{confine:true,backgroundColor:'#151635',borderColor:'#6a6a9d',textStyle:{color:'#f0edff',fontSize:13},
    formatter:(p:any)=>p.dataType==='edge'
      ? [safe(p.data.relation),safe(title(p.data.source))+' / '+safe(title(p.data.target)),safe(p.data.anchors?.join(' · '))].filter(Boolean).join('<br/>')
      : safe(p.data.name)+'<br/>'+safe(p.data.category)+' · '+p.data.document_count+' 条材料'},
  series:[{
    type:'graph', layout:'none', preserveAspect:'contain', roam:true, draggable:true, cursor:'move',
    scaleLimit:{min:.6,max:5}, nodeScaleRatio:.55, selectedMode:props.compact?false:'single',
    left:props.compact?'8%':'9%', right:props.compact?'8%':'9%', top:'13%',bottom:'13%',
    labelLayout:{hideOverlap:true},
    label:{position:'bottom',distance:7,color:'#dddff4',fontSize:props.compact?10:12,textBorderColor:'#101127',textBorderWidth:2},
    emphasis:{focus:'adjacency',label:{show:true,color:'#fff'},lineStyle:{width:3,opacity:1}},
    select:{itemStyle:{borderColor:'#fff',borderWidth:3,shadowBlur:24,opacity:1},label:{show:true,color:'#fff',fontWeight:700}},
    blur:{itemStyle:{opacity:.28},lineStyle:{opacity:.2},label:{opacity:.3}},
    data:visible.value.map(n=>{
      const related=linked.value.has(n.id)
      const manual=props.pinned.includes(n.event_id)
      const color=themeColor(n.category)
      const size=(related?15:10)+Math.min(8,Math.sqrt(n.document_count||1)*2)
      return {...n,...placement.value.get(n.id),symbolSize:size,
        label:{show:related || manual || (!props.compact && (spotlight.value.has(n.id)||visible.value.length<=18)),position:alternate.value.has(n.id)?'top':'bottom',formatter:()=>n.name.length>(props.compact?9:12)?n.name.slice(0,props.compact?9:12)+'…':n.name},
        itemStyle:{color:{type:'radial',x:.36,y:.31,r:.72,colorStops:[{offset:0,color:'#f6f4ff'},{offset:.46,color},{offset:1,color:color+'a8'}]},
          opacity:related||manual?1:.82,borderWidth:manual?2:1,
          borderColor:manual?'#fff':color,shadowBlur:related||manual?15:6,shadowColor:color+'8c'}}
    }),
    links:edges.value.map(e=>({...e,
      symbol:e.directed?['none','arrow']:['none','none'],symbolSize:8,
      lineStyle:{color:e.status==='reviewed'?relationColors.reviewed:relationColors.candidate,type:e.status==='reviewed'?'solid':'dashed',
        width:e.status==='reviewed'?2.5:1.7,opacity:e.status==='reviewed'?.96:.78,curveness:.13}}))}]
}))
function selectNode(n:Node) { chosenNodeId.value=n.id;chosenLinkKey.value='';locating.value=false;dismissed.value=false }
function selectLink(e:Row) { chosenLinkKey.value=edgeKey(e);chosenNodeId.value='';dismissed.value=false }
function select(item:Row|undefined) {
  if (!item) return
  const node=byId.value.get(item.id)
  if (node && !props.compact && chosenNodeId.value===node.id && !dismissed.value) dismissed.value=true
  else if (node) props.compact ? emit('open',node.event_id) : selectNode(node)
  else if (item.source) props.compact ? emit('expand') : selectLink(item)
}
async function apply(changeMode:'add'|'remove',ids:number[]) {
  working.value=true
  try { await props.change(changeMode,ids); mode.value=null }
  catch(e:any){ emit('message',e.message) }
  finally { working.value=false }
}
</script>

<template>
  <div v-if="!compact" class="star-toolbar">
    <div class="star-actions">
      <button class="button primary" @click="mode='add'"><PlusCircle :size="16"/>选择事件上图</button>
      <button class="button" :disabled="!eligible.length" @click="mode='remove'"><MinusCircle :size="16"/>选择事件下图</button>
    </div>
    <div class="star-actions">
      <button class="button compact" :aria-expanded="locating" @click="locating=!locating"><Search :size="15"/>定位节点</button>
      <label class="checkbox-label"><input v-model="hideIndependent" type="checkbox">隐藏独立节点</label><label class="checkbox-label"><input v-model="onlyReviewed" type="checkbox">只画人工确认线</label>
    </div>
  </div>
  <div v-if="locating&&!compact" class="star-locate">
    <label class="star-search"><Search :size="15"/><input v-model="query" type="search" placeholder="查图上事件标题或编号" aria-label="搜索图上事件"></label>
    <div><button v-for="n in matching.slice(0,12)" :key="n.id" class="text-button" @click="selectNode(n)">{{n.name}}</button></div>
    <p v-if="!matching.length" class="muted">没有匹配的节点</p>
  </div>
  <div class="star-layout" :class="{'star-compact':compact}">
    <section class="star-main" aria-label="事件关系总图">
      <div class="star-map">
        <div class="star-summary"><span><b>{{visible.length}}</b> 个事件</span><span><b>{{edges.length}}</b> 条连线</span><span><b>{{visible.length-linked.size}}</b> 个独立</span></div>
        <div class="star-map-actions">
          <button v-if="!compact && visible.length" class="icon-button" title="复位视图" aria-label="复位视图" @click="reset++"><RotateCcw :size="16"/></button>
          <button v-if="compact" class="icon-button" title="打开完整星图" aria-label="打开完整星图" @click="emit('expand')"><Maximize :size="16"/></button>
        </div>
        <Chart v-if="visible.length" :key="plotKey" :option="option" :selected-graph-index="selectedGraphIndex" @select="select" />
        <div v-else class="star-empty"><GitBranch :size="30"/><p>{{hideIndependent ? '当前范围内暂无符合条件的连线' : '当前图上没有事件'}}</p><button v-if="hideIndependent" class="text-button" @click="hideIndependent=false">显示独立节点</button><button class="button compact" @click="compact?emit('expand'):mode='add'">选择事件</button></div>
        <div v-if="visible.length" class="atlas-legend" aria-label="星图图例">
          <div aria-label="事件主题">
            <span v-for="theme in visibleThemes" :key="theme"><i :style="{'--swatch':themeColor(theme)}"/>{{theme}}</span>
          </div>
          <div aria-label="连线类型">
            <span><b class="candidate-line" :style="{borderColor:relationColors.candidate}"/>关联候选</span>
            <span><b class="reviewed-line" :style="{borderColor:relationColors.reviewed}"/>人工确认</span>
          </div>
        </div>
      </div>
      <div v-if="!compact" class="star-caption">拖动节点可调整位置，连线随节点移动。拖动空白处可平移，滚轮或双指可缩放。点击节点或连线查看详情。</div>
    </section>
    <div v-if="!compact && !dismissed && (chosenNode||chosenLink)" class="star-inline-detail" aria-label="星图详情">
      <div class="star-detail-heading"><b>{{chosenLink?'连线依据':'事件详情'}}</b><button class="text-button" @click="dismissed=true">收起详情</button></div>
      <section v-if="chosenNode" class="star-detail">
        <small class="star-detail-category"><i :style="{background:themeColor(chosenNode.category)}"/>{{chosenNode.category}} · #{{chosenNode.event_id}}</small>
        <h3>{{chosenNode.name}}</h3>
        <p>{{chosenNode.document_count}} 条材料 · {{date(chosenNode.latest_at)}} 入库</p>
        <div class="star-actions">
          <button class="button compact" @click="emit('open',chosenNode.event_id)">打开事件档案</button>
          <button class="text-button" :disabled="working" @click="apply('remove',[chosenNode.event_id])">将此事件下图</button>
        </div>
        <p v-if="!neighbors.length">此事件在当前图中为独立节点。</p>
        <button v-for="e in neighbors" :key="edgeKey(e)" class="star-neighbor" @click="selectLink(e)">{{title(e.source===chosenNode.id?e.target:e.source)}}<small>{{e.status==='reviewed'?'人工确认':'关联候选'}}</small></button>
      </section>
      <section v-else-if="chosenLink" class="star-detail">
        <span class="atlas-badge" :class="{reviewed:chosenLink.status==='reviewed'}">{{chosenLink.status==='reviewed'?'人工确认':'待核对'}}</span>
        <h3>{{chosenLink.relation}}</h3>
        <p>{{chosenLink.basis}}</p>
        <div v-for="id in [chosenLink.source,chosenLink.target]" :key="id" class="star-evidence">
          <button class="atlas-event-link" @click="selectNode(byId.get(id)!)">{{title(id)}}</button>
          <a v-for="d in (chosenLink.evidence||[]).filter((d:Row)=>d.event_id===byId.get(id)?.event_id)" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer"><ExternalLink :size="13"/>{{d.source_name}} · {{d.title}}</a>
        </div>
        <button v-if="chosenLink.relation_id" class="text-button remove-action" @click="emit('remove',chosenLink.relation_id)">停用人工关系</button>
      </section>
    </div>
  </div>
  <EventSelection v-if="mode" :mode="mode" :plotted="mode==='add'?visible:eligible" :limit="mode==='add'?limit:eligible.length" :catalog="catalog" :window="catalogWindow" :busy="working" @close="!working&&(mode=null)" @apply="ids=>mode&&apply(mode,ids)" />
</template>
