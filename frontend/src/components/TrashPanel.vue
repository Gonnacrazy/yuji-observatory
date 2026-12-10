<script setup lang="ts">
import { ref, watch, onMounted } from 'vue'
import { api, post, date, type Row } from '../api'
const props=defineProps<{revision:number}>()
const emit=defineEmits<{changed:[];message:[msg:string]}>()
const open=ref(false), records=ref<Row[]>([])
const kinds:Record<string,string>={events:'事件',samples:'材料',jobs:'采样任务'}
async function load(){try{records.value=await api('/library/trash')}catch(e:any){emit('message',e.message)}}
watch(()=>props.revision,load);onMounted(load)
async function restore(row:Row){try{await post('/library/'+row.kind+'/'+row.id+'/restore');emit('changed');await load()}catch(e:any){emit('message',e.message)}}
</script><template>
<section v-if="records.length" class="panel integration-form"><button class="panel-head trash-toggle" @click="open=!open" :aria-expanded="open">旧版回收站 <span>{{ open?'收起':'展开' }}</span></button>
<div v-if="open" class="integration-body"><p v-if="!records.length" class="muted">回收站为空</p><article v-for="r in records" :key="r.kind+r.id" class="trash-row"><span class="badge">{{ kinds[r.kind] }}</span><strong>{{ r.title }}</strong><small>{{ date(r.deleted_at) }}</small><button class="text-button" @click="restore(r)">恢复</button></article></div>
</section></template>
