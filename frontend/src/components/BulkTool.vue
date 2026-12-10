<script setup lang="ts">
import {Archive,ArchiveRestore,ChevronDown,Trash2} from 'lucide-vue-next'
import {ref} from 'vue'
import TimePicker from './TimePicker.vue'
import {manage,validWindow,units,type Kind,type TimeWindow} from '../management'
const props=withDefaults(defineProps<{kind:Kind;action:'delete'|'archive'|'restore';section?:string}>(),{section:'active'})
const emit=defineEmits<{changed:[];message:[text:string]}>()
const w=ref<TimeWindow>({preset:'today'}),busy=ref(false)
const sectionChoice=ref(props.section)
const verb={archive:'归档',delete:'永久删除',restore:'恢复'}
async function run(){busy.value=true;try{if(await manage(props.kind,props.action,w.value,sectionChoice.value)){emit('changed');emit('message','已'+verb[props.action])}}catch(e:any){emit('message',e.message)}finally{busy.value=false}}
</script><template><details class="range-tool" :class="action"><summary><component :is="{archive:Archive,restore:ArchiveRestore,delete:Trash2}[action]" :size="19" aria-hidden="true"/><span>按范围{{verb[action]}}</span><ChevronDown class="range-chevron" :size="16" aria-hidden="true"/></summary><div class="range-body"><TimePicker v-model="w" :label="verb[action]+'范围'"/><label v-if="kind==='events'&&action==='delete'">事件状态<select v-model="sectionChoice"><option value="active">未归档</option><option value="archived">已归档</option><option value="all">包含两者</option></select></label><p>独立于列表筛选{{kind==='samples'||kind==='jobs'?'，覆盖全部平台':''}}，按{{kind==='events'?'事件首次发现':kind==='samples'||kind==='documents'?'材料入库':'任务创建'}}时间选择{{units[kind]}}。{{action==='delete'?'确认后不可恢复。':''}}</p><button class="button compact" :class="{'danger-button':action==='delete'}" :disabled="busy||!validWindow(w)" @click="run">预览{{verb[action]}}范围</button></div></details></template>
