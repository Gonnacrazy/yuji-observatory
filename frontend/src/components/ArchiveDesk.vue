<script setup lang="ts">
import {ArchiveRestore,Trash2} from 'lucide-vue-next'
import {onMounted,ref,watch} from 'vue'
import {api,date,type Row} from '../api'
import {manage} from '../management'
import BulkTool from './BulkTool.vue'
import RecordPager from './RecordPager.vue'
const emit=defineEmits<{changed:[];message:[msg:string]}>()
const props=defineProps<{revision:number}>()
const q=ref(''),page=ref(0),items=ref<Row[]>([]),count=ref<number|null>(null)
const shownPage=ref(0)
const pageSize=30
let generation=0
async function load(){
  const request=++generation
  try {
    const params=new URLSearchParams({q:q.value,offset:String(page.value*pageSize)})
    const result=await api<{items:Row[];total:number}>('/manage/archives?'+params)
    if(request!==generation) return
    const lastPage=Math.max(0,Math.ceil(result.total/pageSize)-1)
    if(page.value>lastPage) { page.value=lastPage;return }
    shownPage.value=page.value
    count.value=result.total
    items.value=result.items
  } catch(e:any) {
    if(request!==generation) return
    page.value=shownPage.value
    emit('message',e.message)
  }
}
async function act(r:Row,a:'delete'|'restore'){try{if(await manage(r.kind,a,{preset:'all'},'archived',r.id))emit('changed')}catch(e:any){emit('message',e.message)}}
watch(q,()=>page.value=0);watch([q,page,()=>props.revision],load);onMounted(load)
</script><template><section class="panel"><div class="panel-head"><h2>归档库</h2></div><div class="history-controls"><input v-model.trim="q" type="search" maxlength="100" aria-label="查询归档标题" placeholder="查询已归档标题"><BulkTool kind="events" action="restore" section="archived" @changed="emit('changed')" @message="emit('message',$event)"/><BulkTool kind="events" action="delete" section="archived" @changed="emit('changed')" @message="emit('message',$event)"/></div>
<div class="archive-list"><article v-for="r in items" :key="r.kind+r.id"><div><small>{{r.kind==='events'?'事件':'材料'}} · {{date(r.stamp,true)}}</small><strong>{{r.title}}</strong></div><button class="record-action restore" @click="act(r,'restore')"><ArchiveRestore :size="17"/>恢复展示</button><button class="record-action delete" @click="act(r,'delete')"><Trash2 :size="17"/>永久删除</button></article><p v-if="!items.length" class="empty">{{count===null?'正在读取归档…':'没有匹配的归档记录'}}</p></div>
<RecordPager v-if="count!==null" :page="shownPage" :total="count" :size="pageSize" :pending="page!==shownPage"
  unit="条记录" label="归档库分页" @change="page=$event"/></section></template>
