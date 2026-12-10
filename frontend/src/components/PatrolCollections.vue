<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Trash2 } from 'lucide-vue-next'
import { api, date, post, type Row } from '../api'
import RecordPager from './RecordPager.vue'

const props = defineProps<{taskId:number; running:boolean; eventCount:number; captureSummary:string;
  assessmentId?:number; dimensions:Record<string,string>}>()
const emit = defineEmits<{message:[text:string];open:[eventId:number];removed:[]}>()
const detail = ref<Row | null>(null)
const page = ref(0), query = ref(''), applied = ref('')
const picked = ref<number[]>([])
const loading = ref(false), removing = ref(false)
const loadError = ref('')
const rows = computed<Row[]>(() => detail.value?.events || [])
const pagePicked = computed(() => rows.value.length > 0 && rows.value.every(event => picked.value.includes(event.id)))
let version = 0

async function load(showError = false) {
  const request = ++version
  loading.value = true
  try {
    const params = new URLSearchParams({q:applied.value,page:String(page.value+1)})
    const response = await api('/patrol/collections/'+props.taskId+'?'+params)
    if (request !== version) return
    detail.value = response
    page.value = response.page-1
    loadError.value = ''
  } catch (e: any) {
    if (request === version) loadError.value = e.message
    if (showError && request === version) emit('message',e.message)
  } finally {
    if (request === version) loading.value = false
  }
}

function togglePage() {
  const visible = rows.value.map(event => event.id)
  picked.value = pagePicked.value ? picked.value.filter(id => !visible.includes(id)) :
    [...new Set([...picked.value,...visible])]
}

function search() {
  applied.value = query.value
  changePage(0)
}

function changePage(index: number) {
  page.value = index
  void load(true)
}

function clearSearch() {
  query.value = ''
  search()
}

async function remove() {
  const ids = [...picked.value]
  if (!ids.length || !window.confirm(`将所选 ${ids.length} 个事件从「${detail.value?.name}」剔除？`)) return
  removing.value = true
  try {
    const result = await post('/patrol/collections/'+props.taskId+'/events/remove',{event_ids:ids})
    picked.value = []
    await load(true)
    emit('removed')
    emit('message',`已从本任务剔除 ${result.removed} 个事件`)
  } catch (e: any) {
    emit('message',e.message)
  } finally {
    removing.value = false
  }
}

let timer: ReturnType<typeof setInterval>
watch(() => [props.eventCount,props.assessmentId], () => { if (!removing.value) void load() })
onMounted(() => {
  void load(true)
  timer = setInterval(() => { if (props.running && !loading.value && !removing.value) void load() },5000)
})
onUnmounted(() => { version++; clearInterval(timer) })
</script>

<template>
  <section class="panel integration-form collection" aria-labelledby="patrol-events-title">
    <div class="panel-head"><h2 id="patrol-events-title">任务事件</h2><small>累计 {{ props.eventCount }} 个</small></div>
    <div class="integration-body">
      <div class="collection-context">
        <p v-if="props.captureSummary">{{ props.captureSummary }}</p>
        <p class="muted">命中本任务条件的材料按事件归并，各来源完成后陆续收录。</p>
      </div>
      <div class="collection-filters">
        <form class="collection-search" @submit.prevent="search">
          <label>查找本任务事件<input v-model.trim="query" maxlength="120" placeholder="输入事件标题关键词" /></label>
          <button class="button" type="submit">查询</button>
        </form>
        <button type="button" class="button collection-remove" :disabled="!picked.length || picked.length>500 || removing" @click="remove">
          <Trash2 :size="16" />剔除所选<template v-if="picked.length">（{{ picked.length }}）</template>
        </button>
      </div>
      <p v-if="picked.length>500" class="muted">一次可剔除最多 500 个事件，请分批选择。</p>
      <p v-if="applied" class="muted collection-query">标题筛选「{{ applied }}」<button type="button" class="text-button" @click="clearSearch">清除筛选</button></p>
      <p v-if="loadError" class="source-error" role="alert">事件列表读取失败。<button type="button" class="text-button" :disabled="loading" @click="load(true)">重试</button></p>
      <div v-if="rows.length" class="collection-events">
        <label class="checkbox-label collection-select">
          <input type="checkbox" :checked="pagePicked" :disabled="removing" @change="togglePage" />选中本页
        </label>
        <article v-for="event in rows" :key="event.id" class="collection-event">
          <input v-model="picked" type="checkbox" :value="event.id" :aria-label="'选择事件 ' + event.title" :disabled="removing" />
          <div>
            <button type="button" class="event-title" @click="emit('open',event.id)">{{ event.title }}</button>
            <p class="muted">{{ event.category }} · {{ date(event.first_seen,true) }} 收录<span v-if="event.first_round"> · 第 {{ event.first_round }} 轮</span></p>
            <details v-if="event.screening && Object.keys(event.screening).length" class="collection-evidence">
              <summary>{{ Object.keys(event.screening).map(key => props.dimensions[key]).filter(Boolean).join(' · ') }}</summary>
              <ul>
                <li v-for="(signal,key) in event.screening" :key="key">
                  {{ props.dimensions[String(key)] }}<span v-if="key !== 'public_affairs'">
                    · {{ signal.direct_ids.length ? '直接措辞，待复核' : '转述或不确定表述，待复核' }}</span>
                </li>
              </ul>
              <a v-for="doc in event.screening_evidence" :key="doc.id" :href="doc.url" target="_blank" rel="noopener noreferrer">
                {{ doc.source_name }} · 证据 #{{ doc.id }}
              </a>
            </details>
            <p v-else-if="event.screening" class="muted">已检查，三类线索均未命中。</p>
          </div>
          <span v-if="event.impact" class="impact-tag" :data-level="event.impact">{{ event.impact }}</span>
        </article>
      </div>
      <p v-else-if="!loadError" class="muted" role="status">{{ !detail && loading ? '正在读取本任务事件…' :
        applied ? '没有符合查询条件的事件。' : '本任务还没有收录事件。' }}</p>
      <RecordPager v-if="detail?.total" :page="page" :total="detail.total" :size="20" unit="个事件" label="巡查任务事件分页" @change="changePage" />
    </div>
  </section>
</template>

<style scoped>
.collection-filters { display:flex; align-items:end; justify-content:space-between; flex-wrap:wrap; gap:10px; }
.collection-context { display:grid; gap:4px; }
.collection-query button { margin-inline-start:8px; }
.collection-search { display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:end; gap:8px; flex:1 1 280px; max-width:540px; }
.collection-remove { flex-shrink:0; }
.collection-select { min-height:36px; padding:5px 0; }
.collection-events { border-top:1px solid var(--border); }
.collection-event { display:grid; grid-template-columns:auto minmax(0,1fr) auto; align-items:center; gap:12px; padding:12px 0; border-bottom:1px solid var(--border); }
.collection-event .event-title { text-align:left; overflow-wrap:anywhere; }
.collection-event p { margin-top:4px; font-size:12px; }
.collection-event input { width:16px; height:16px; margin-inline:2px; }
.collection-evidence { margin-top:6px; font-size:.8rem; line-height:1.5; }
.collection-evidence summary { cursor:pointer; color:var(--accent); }
.collection-evidence ul { padding-inline-start:1.2em; margin:5px 0; }
.collection-evidence a { display:inline-block; margin:2px 12px 2px 0; }
</style>

<style scoped>
.collection .collection-context { padding-inline-start:12px; border-inline-start:3px solid #b38a63; }
.collection .collection-events { border-top:2px solid #41536c; }
.collection .collection-select { display:flex; min-height:40px; padding-inline:12px; background:#edf1f5; color:#374c68; }
.collection .collection-event { align-items:baseline; padding:14px 12px; }
.collection .collection-event:has(>input:checked) { background:#edf2fc; box-shadow:inset 3px 0 #4067aa; }
.collection .event-title { font-size:1.03rem; line-height:1.55; }
.collection .collection-evidence[open] { padding:9px 13px; background:#f4f5f5; border-inline-start:2px solid #8497b2; }
.collection .collection-evidence a { text-underline-offset:3px; }
@media (max-width:550px) {
 .collection .collection-event { grid-template-columns:auto minmax(0,1fr); gap:5px 10px; padding-inline:5px; }
 .collection .impact-tag { grid-column:2; justify-self:start; }
}
</style>
