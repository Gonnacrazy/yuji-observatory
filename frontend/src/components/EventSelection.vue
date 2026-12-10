<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Search, X } from 'lucide-vue-next'
import { date, post, type Row } from '../api'
import TimePicker from './TimePicker.vue'
import { validWindow, type TimeWindow } from '../management'

const props = defineProps<{ mode:'add'|'remove'|'event'; plotted:Row[]; limit:number; busy:boolean; window?:TimeWindow; catalog?:(query:string,offset:number,window:TimeWindow)=>Promise<{items:Row[];total:number}> }>()
const emit = defineEmits<{close:[];apply:[ids:number[],record?:Row]}>()
const query = ref('')
const searchInput = ref<HTMLInputElement>()
onMounted(()=>searchInput.value?.focus())
const page = ref(0)
const selected = ref<number[]>([])
const items = ref<Row[]>([])
const total = ref(0)
const window = ref<TimeWindow>(props.window || {preset:'all'})
const busyList = ref(false)
const remembered = new Map<number,Row>()
const error = ref('')
const step = 12
let request = 0, timer:ReturnType<typeof setTimeout>
const plottedIds = computed(()=>new Set(props.plotted.map(n=>n.event_id)))
const matches = computed(()=>props.plotted.filter(n=>n.name.toLowerCase().includes(query.value.trim().toLowerCase())||('#'+n.event_id).includes(query.value.trim())))
const options = computed(()=>props.mode!=='remove'?items.value:matches.value.slice(page.value*step,(page.value+1)*step))
const matchingCount = computed(()=>props.mode==='remove'?matches.value.length:total.value)
const pages = computed(()=>Math.ceil(matchingCount.value/step))

async function load() {
  if (props.mode==='remove' || !validWindow(window.value)) return
  const run = ++request
  busyList.value=true
  try {
    const term=query.value.trim(), offset=page.value*step
    const response = props.catalog
      ? await props.catalog(term,offset,window.value)
      : await post('/observatory/theme/events/page',{theme:'',search:term,offset,window:window.value})
    if (run!==request) return
    items.value=response.items
    total.value=response.total
    if (page.value>Math.max(0,pages.value-1)) {
      page.value=Math.max(0,pages.value-1)
      return
    }
    items.value.forEach(item=>remembered.set(item.id,item))
    error.value=''
  } catch (e:any) {
    if (run===request) error.value=e.message
  } finally {
    if (run===request) busyList.value=false
  }
}
watch([query,window],()=>{
  request++
  page.value=0
  clearTimeout(timer)
  items.value=[]
  error.value=''
  total.value=0
  busyList.value=props.mode!=='remove' && validWindow(window.value)
  if (busyList.value) timer=setTimeout(load,180)
})
watch(page,()=>{clearTimeout(timer);void load()})
onBeforeUnmount(()=>{ request++;clearTimeout(timer) })
void load()
</script>
<template>
  <Teleport to="body">
    <div class="modal-backdrop star-picker-backdrop" @click.self="emit('close')" @keydown.esc.stop="emit('close')">
      <section class="modal star-picker" role="dialog" aria-modal="true" aria-labelledby="star-picker-title">
        <header><h2 id="star-picker-title">{{mode==='event'?'选择对比事件':mode==='add'?'选择事件上图':'选择事件下图'}}</h2><button class="icon-button" aria-label="关闭事件选择" @click="emit('close')"><X :size="20"/></button></header>
        <div class="modal-body">
          <label class="star-search"><Search :size="17"/><input ref="searchInput" v-model="query" type="search" maxlength="100" placeholder="搜索标题或输入事件编号" aria-label="搜索可选事件" /></label>
          <div v-if="mode!=='remove'" class="star-picker-filters"><TimePicker v-model="window" label="首次发现时间" allow-all/></div>
          <p v-if="mode==='add'" class="muted">可跨页和时段保留选择，确认后加入当前星图。</p>
          <p v-else-if="mode==='remove'" class="muted">从当前星图移出后，可通过检索重新上图。</p>
          <p v-if="!validWindow(window)" class="source-error">请选择有效的开始和结束时间。</p>
          <p v-else-if="error" class="source-error">{{error}}</p>
          <div v-else-if="mode!=='remove' && busyList" class="empty small">正在查询事件…</div>
          <div v-else class="star-picker-list">
            <label v-for="n in options" :key="n.event_id||n.id" :class="{inactive:mode==='add'&&plottedIds.has(n.id)}">
              <input v-model="selected" type="checkbox" :value="n.event_id||n.id"
                :disabled="busy || (mode==='add'&&plottedIds.has(n.id)) || (!selected.includes(n.event_id||n.id)&&selected.length>=limit)">
              <span><strong>{{n.title||n.name}}</strong><small>#{{n.event_id||n.id}} · {{n.category}} · {{n.document_count}} 条材料<span v-if="n.first_seen"> · {{date(n.first_seen,true)}} 首次发现</span></small></span>
              <em v-if="mode==='add'&&plottedIds.has(n.id)">已在图上</em>
            </label>
            <div v-if="!options.length" class="empty small">没有匹配的事件</div>
          </div>
          <div class="star-picker-pager"><button class="button compact" :disabled="page===0||busy||busyList" @click="page--">上一页</button><span>{{pages ? page+1 : 0}} / {{pages}} 页 · 共 {{matchingCount}} 个</span><button class="button compact" :disabled="page+1>=pages||busy||busyList" @click="page++">下一页</button></div>
        </div>
        <footer><span>已选 {{selected.length}} 个事件</span><button class="button primary" :disabled="!selected.length||busy" @click="emit('apply',selected,remembered.get(selected[0]))">{{busy?'正在更新…':mode==='event'?'确认对比':mode==='add'?'确认上图':'确认下图'}}</button></footer>
      </section>
    </div>
  </Teleport>
</template>
