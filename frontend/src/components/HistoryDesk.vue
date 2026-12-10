<script setup lang="ts">
import {ref,watch,onMounted,onUnmounted} from 'vue'
import {ChevronDown,ChevronRight,Trash2} from 'lucide-vue-next'
import {api,post,date,type Row} from '../api'
import {manage,validWindow,type TimeWindow,type Kind} from '../management'
import TimePicker from './TimePicker.vue'
import BulkTool from './BulkTool.vue'
import TaskProgress from './TaskProgress.vue'
const props=defineProps<{kind:'tasks'|'manual'|'jobs'|'samples';job?:string;revision:number}>()
const emit=defineEmits<{changed:[];message:[msg:string];open:[id:number];showJob:[id:string];clearJob:[]}>()
const w=ref<TimeWindow>({preset:'all'}),q=ref(''),platform=ref(''),opened=ref(['today']),pages=ref<Record<string,number>>({})
const groups=ref<Row[]>([]), selected=ref(''),detail=ref<Row|null>(null),error=ref(''),detailError=ref(''),loaded=ref(false)
const platforms:Record<string,string>={xhs:'小红书',dy:'抖音',wb:'微博',wechat:'微信公众号'}
const kinds:Record<string,string>={collect:'手动巡查',scheduled_collect:'定时巡查',question:'证据问答',verify:'争议复核',brief:'事件简报',followup:'增量跟进',daily_intelligence:'情报撰写',campaign_report:'专项情报撰写',situation_brief:'大屏态势研判',model_probe:'模型接口验证'}
const states:Record<string,string>={queued:'排队中',waiting:'等待',running:'运行中',completed:'已完成',partial:'部分完成',interrupted:'已中断',failed:'失败',cancelled:'已取消',empty:'无新增'}
const labels={tasks:'最近任务',manual:'手动巡查 · 已完成',jobs:'采样任务',samples:'采样结果'}
let generation=0,detailGen=0,timer:ReturnType<typeof setInterval>
function title(r:Row){return r.title||kinds[r.kind]||r.kind}
function toggle(k:string){opened.value=opened.value.includes(k)?opened.value.filter(x=>x!==k):[...opened.value,k]}
function page(k:string,v:number){pages.value={...pages.value,[k]:v}}
function closeDetail(){detailGen++;selected.value='';detail.value=null;detailError.value=''}
async function loadDetail(id:string){
 const n=++detailGen
 try{const data=await api((props.kind==='jobs'?'/history/job/':'/tasks/')+id);if(n===detailGen){detail.value=data;detailError.value=''}}
 catch(e:any){if(n===detailGen)detailError.value=e.message}
}
function select(r:Row){
 if(selected.value===String(r.id)){closeDetail();return}
 closeDetail();selected.value=String(r.id)
 if(props.kind!=='samples')void loadDetail(selected.value)
}
async function load(){
 const n=++generation
 if(!validWindow(w.value)){groups.value=[];error.value='请选择有效的起止时间';return}
 try{
  const data=await post('/history/'+props.kind,{window:w.value,q:q.value,platform:platform.value,job:props.job||'',pages:pages.value,opened:opened.value})
  if(n!==generation)return
  groups.value=data;error.value='';loaded.value=true
  if(selected.value&&!data.some((g:Row)=>g.items.some((r:Row)=>String(r.id)===selected.value)))closeDetail()
 }catch(e:any){if(n===generation){error.value=e.message;groups.value=[]}}
}
async function remove(r:Row){try{if(await manage(props.kind as Kind,'delete',{preset:'all'},'active',r.id)){closeDetail();emit('changed');await load()}}catch(e:any){emit('message',e.message)}}
async function jobAction(id:string,action:string){try{await post('/platforms/jobs/'+id+'/'+action);await load();await loadDetail(id)}catch(e:any){emit('message',e.message)}}
watch([w,q,platform,()=>props.job],()=>{pages.value={};closeDetail()},{deep:true})
watch([w,q,platform,opened,pages,()=>props.job,()=>props.revision],load,{deep:true,immediate:true})
onMounted(()=>{timer=setInterval(()=>{void load();if(selected.value&&props.kind!=='samples')void loadDetail(selected.value)},8000)})
onUnmounted(()=>{clearInterval(timer);generation++;detailGen++})
</script>
<template><section class="history-desk panel" :id="kind==='samples'?'sample-library':undefined">
<div class="panel-head"><h2>{{labels[kind]}}</h2><span class="record-total">{{groups.reduce((n,g)=>n+g.count,0)}} 条</span></div>
<div class="history-controls"><TimePicker v-model="w" label="展示时间" allow-all/><template v-if="kind==='jobs'||kind==='samples'"><label><span>检索</span><input v-model.trim="q" :aria-label="kind==='jobs'?'查询采样任务':'查询采样材料'" :placeholder="kind==='jobs'?'采样词、平台或编号':'标题、正文、链接或采样词'" maxlength="100"></label>
<label v-if="kind==='samples'"><span>平台</span><select v-model="platform" aria-label="筛选采样平台"><option value="">全部平台</option><option v-for="(label,id) in platforms" :key="id" :value="id">{{label}}</option></select></label></template>
<button v-if="job" class="text-button" @click="emit('clearJob')">清除任务筛选 ×</button></div>
<div class="history-tools"><span>以北京时间分组 · 每条记录只出现一次</span><BulkTool :kind="kind" action="delete" @message="emit('message',$event)" @changed="emit('changed');load()"/></div>
<p v-if="error" class="source-error">{{error}}</p><p v-if="!loaded&&!error" class="empty">正在读取记录…</p>
<section v-for="g in groups" :key="g.key" class="time-group" :class="{current:g.key==='today'}">
<button class="group-heading" :aria-expanded="opened.includes(g.key)" @click="toggle(g.key)"><component :is="opened.includes(g.key)?ChevronDown:ChevronRight" :size="16"/><strong>{{g.label}}</strong><span class="group-span">{{g.start?.slice(0,10)||'更早'}}{{g.end?' 至 '+new Date(Date.parse(g.end)-1+8*3600e3).toISOString().slice(0,10):''}}</span><b>{{g.count}}</b></button>
<div v-if="opened.includes(g.key)" class="group-records"><p v-if="!g.count" class="muted no-records">此时间段暂无记录</p>
<article v-for="r in g.items" :key="r.id" class="history-record" :class="{chosen:selected===String(r.id)}">
<div class="record-bar"><button class="record-toggle" :aria-expanded="selected===String(r.id)" @click="select(r)"><time>{{date(r.stamp,true)}}</time><strong>{{title(r)}}</strong><span v-if="r.status" class="state-pill" :class="{healthy:r.status==='completed',error:r.status==='failed'}">{{states[r.status]||r.status}}</span><component :is="selected===String(r.id)?ChevronDown:ChevronRight" :size="15"/></button><button class="record-action delete" :aria-label="'永久删除 '+title(r)" :disabled="['running','queued','waiting'].includes(r.status)" @click="remove(r)"><Trash2 :size="17"/>删除</button></div>
<div v-if="g.key==='today'||selected===String(r.id)" class="record-summary">
<template v-if="kind==='samples'">{{r.source_name}} · 热度 {{r.raw_heat??'未提供'}} <span v-if="r.rank">· 榜位 #{{r.rank}}</span> <a :href="r.url" target="_blank" rel="noopener noreferrer">原文 ↗</a></template>
<template v-else-if="kind==='jobs'">{{platforms[r.platform]}} · 获取 {{r.captured}} 条 · 新增 {{r.imported}} 条 · {{r.engine==='web'?'网页采样':'MediaCrawler'}}</template>
<template v-else>{{r.event_title||'多源巡查'}} · {{r.step_count}} 个执行步骤 · {{r.input_tokens+r.output_tokens}} Token</template></div>
<div v-if="selected===String(r.id)" class="inline-detail">
<TaskProgress v-if="['queued','waiting','running'].includes(detail?.status||r.status)"
  :status="detail?.status||r.status" :title="title(r)" :detail="detail?.progress?.message || detail?.steps?.at(-1)?.message"/>
<template v-if="kind==='samples'"><p>材料 #{{r.id}} · 发布时间 {{date(r.published_at,true)}}</p><a :href="r.url" target="_blank" rel="noopener noreferrer">查看原文 ↗</a> <button class="text-button" @click="emit('open',r.event_id)">打开所属事件</button></template>
<template v-else><small>任务 {{r.id}} · 结束 {{date(r.finished_at,true)}}</small><p v-if="detailError" class="source-error">{{detailError}}</p><p v-else-if="!detail">正在读取详情…</p>
<template v-if="kind==='jobs' && detail"><p>{{detail.progress?.message||r.error||'本次采样已记录'}}</p><button v-if="r.captured" class="button compact" @click="emit('showJob',r.id)">查看本次材料</button><p v-for="(h,i) in detail.progress?.history" :key="i">{{h.message}}</p><p v-if="detail.progress?.error_type">{{detail.progress.error_type}}</p><img v-if="detail.qr" class="job-qr" :src="detail.qr" alt="采样平台登录二维码"><button v-if="r.status==='running'&&r.engine==='web'" class="button" @click="jobAction(r.id,'continue')">已完成验证，继续采样</button><button v-if="r.status==='running'" class="text-button" @click="jobAction(r.id,'stop')">停止采样</button></template>
<template v-else-if="detail"><p v-if="detail.question">{{detail.question}}</p><p v-if="detail.result?.summary">{{detail.result.summary}}</p><p v-for="(f,i) in detail.result?.findings||[]" :key="i">{{f.text}}</p><p v-if="detail.error" class="source-error">{{detail.error}}</p><ol v-if="detail.steps?.length" class="step-list"><li v-for="(s,i) in detail.steps" :key="i"><b>{{s.role}}</b> {{s.message}} <time>{{date(s.time)}}</time></li></ol><p v-else>此任务没有记录执行步骤。</p><details v-if="detail.result"><summary>完整结果</summary><pre>{{JSON.stringify(detail.result,null,2)}}</pre></details></template></template>
</div></article><div v-if="g.count>20" class="pager"><button :disabled="!g.page" @click="page(g.key,g.page-1)">上一页</button>第 {{g.page+1}} / {{Math.ceil(g.count/20)}} 页<button :disabled="(g.page+1)*20>=g.count" @click="page(g.key,g.page+1)">下一页</button></div></div>
</section></section></template>
