<script setup lang="ts">
import TaskProgress from './TaskProgress.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { CalendarDays, ExternalLink, FileCheck2, FolderClock, Layers3, Pause, Play, Plus, Radio, Search } from 'lucide-vue-next'
import { api, date, number, patch, post, type Row } from '../api'
import Chart from './Chart.vue'

const emit = defineEmits<{message:[text:string]}>()
const options = ref<Row|null>(null)
const list = ref<Row[]>([])
const selected = ref('')
const detail = ref<Row|null>(null)
const tab = ref<'days'|'runs'|'reports'>('days')
const editor = ref(false)
const editingSchedule = ref(false)
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const modelFocus = ref('')
const reportFrom = ref('')
const reportTo = ref('')
const scheduleEnd = ref('')
const scheduleFrequency = ref(1)
const day = ref('')
const q = ref('')
const offset = ref(0)
const total = ref(0)
const materialRows = ref<Row[]>([])
const form = ref({
  name:'',template:'general',keywords:'',sources:[] as string[],steam_app_id:null as number|null,
  start_date:'',end_date:'',frequency:1,history_mode:'none',history_start:'',
})
const states:Record<string,string>={active:'跟进中',paused:'已暂停',upcoming:'待开始',ended:'已结束',
 queued:'排队中',running:'执行中',completed:'已完成',partial:'部分覆盖',failed:'异常',interrupted:'已中断',
 more:'待继续分页',limited:'公开列表有限',unavailable:'暂不可用',deferred:'已推迟',local_only:'本地材料'}
const nameMap=computed(()=>new Map<string,string>((options.value?.sources||[]).map((s:Row)=>[s.id,s.name])))
const sourceName=(id:string)=>nameMap.value.get(id)||id
const terms=computed(()=>[...new Set(form.value.keywords.split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean))])
const canCreate=computed(()=>form.value.name.trim().length>=2 && form.value.sources.length>=1 && form.value.sources.length<=12 &&
  !!form.value.start_date && (!form.value.end_date||form.value.end_date>=form.value.start_date) &&
  (form.value.template==='cve'||terms.value.length>0||(form.value.sources.length===1&&form.value.sources[0]==='steam')) &&
  (!form.value.sources.includes('steam')||!!form.value.steam_app_id) &&
  (form.value.history_mode!=='date'||!!form.value.history_start&&form.value.history_start<form.value.start_date))
const hasRunning=computed(()=>(detail.value?.runs||[]).some((r:Row)=>r.status==='queued'||r.status==='running'))
const reportBusy=computed(()=>(detail.value?.reports||[]).some((r:Row)=>r.state==='queued'||r.state==='running'))
const pendingReport=computed(()=>(detail.value?.reports||[]).find((r:Row)=>['queued','running'].includes(r.state)))
const pendingRun=computed(()=>(detail.value?.runs||[]).find((r:Row)=>['queued','running'].includes(r.status)))
const reportPeriodValid=computed(()=>!reportFrom.value||!reportTo.value||reportFrom.value<=reportTo.value)
const todayRuns=computed(()=>(detail.value?.coverage||[]).find((d:Row)=>d.day===options.value?.today)?.runs||0)
let revision=0, materialRevision=0, disposed=false, timer:ReturnType<typeof setInterval>, searchTimer:ReturnType<typeof setTimeout>

async function load(selectedId=selected.value) {
  const run=++revision
  try {
    const request=selectedId?api<Row>('/campaigns/'+selectedId):Promise.resolve(null)
    const [entries,record]=await Promise.all([api<Row[]>('/campaigns'),request])
    if (disposed||run!==revision) return
    list.value=entries;detail.value=record
    error.value=''
    if (!selected.value&&entries.length) selected.value=entries[0].id
  } catch(e:any){ if(run===revision&&!disposed)error.value=e.message }
  finally{ if(run===revision&&!disposed)loading.value=false }
}
async function loadMaterials(){
  if(!selected.value)return
  const run=++materialRevision
  const params=new URLSearchParams({offset:String(offset.value),q:q.value})
  if(day.value)params.set('day',day.value)
  try {
    const response=await api('/campaigns/'+selected.value+'/materials?'+params)
    if(run!==materialRevision||disposed)return
    materialRows.value=response.materials;total.value=response.total
  }catch(e:any){if(run===materialRevision&&!disposed)emit('message',e.message)}
}
async function refreshOptions(){
  try{
    const value=await api('/campaigns/options')
    if(!disposed)options.value=value
  }catch(e:any){if(!disposed)error.value=e.message}
}
watch(selected,()=>{
  detail.value=null;materialRows.value=[];total.value=0;day.value='';q.value='';offset.value=0
  tab.value='days';editingSchedule.value=false;reportFrom.value='';reportTo.value='';modelFocus.value=''
  void load();void loadMaterials()
})
watch([day,q],()=>{
  offset.value=0
  clearTimeout(searchTimer)
  searchTimer=setTimeout(loadMaterials,180)
})
watch(offset,()=>void loadMaterials())
onMounted(async()=>{
  await Promise.all([load(),refreshOptions()])
  if(!disposed)timer=setInterval(()=>{
    const before=detail.value?.total
    void load().then(()=>{if(before!==detail.value?.total&&tab.value==='days')void loadMaterials()})
    void refreshOptions()
  },10000)
})
onUnmounted(()=>{disposed=true;clearInterval(timer);clearTimeout(searchTimer)})

function useTemplate(key:string){
  form.value.template=key
  form.value.sources=[...(options.value?.templates[key]?.sources||[])]
}
function newCampaign(){
  if(!options.value)return
  form.value={name:'',template:'general',keywords:'',sources:[],steam_app_id:null,
     start_date:options.value.today,end_date:'',frequency:1,history_mode:'none',history_start:''}
  useTemplate('general')
  editor.value=true
}
async function submit(){
  if(!canCreate.value)return
  busy.value=true
  try{
    const result=await post('/campaigns',{
      ...form.value,terms:terms.value,end_date:form.value.end_date||null,
      history_start:form.value.history_mode==='date'?form.value.history_start:null,
      steam_app_id:form.value.sources.includes('steam')?form.value.steam_app_id:null
    })
    editor.value=false;selected.value=result.id
    emit('message',form.value.history_mode!=='none'&&result.state!=='upcoming'?'专项已建立，历史回查已排队':'专项已建立')
  }catch(e:any){emit('message',e.message)}
  finally{busy.value=false}
}

async function action(fn:()=>Promise<any>,message:string){
  busy.value=true
  try{const data=await fn();await load();emit('message',data?.cached?'材料未变，已找到同版本报告':message)}
  catch(e:any){emit('message',e.message)}
  finally{busy.value=false}
}
function run(kind:'regular'|'history'){
  void action(()=>post('/campaigns/'+selected.value+'/runs',{kind}),'巡查批次已排队')
}
function pause(){
  if(!detail.value)return
  const state=detail.value.paused?'resume':'pause'
  void action(()=>post('/campaigns/'+selected.value+'/state/'+state),state==='pause'?'已暂停专项调度':'已恢复专项调度')
}
function editSchedule(){
  if(!detail.value)return
  scheduleEnd.value=detail.value.end_date||''
  scheduleFrequency.value=detail.value.frequency
  editingSchedule.value=true
}
async function saveSchedule(){
  await action(async()=>{await patch('/campaigns/'+selected.value+'/schedule',{end_date:scheduleEnd.value||null,frequency:scheduleFrequency.value});editingSchedule.value=false},'跟进计划已更新')
}
function report(mode:'rules'|'agent'){
  void action(()=>post('/campaigns/'+selected.value+'/reports',{mode,day_from:reportFrom.value||null,day_to:reportTo.value||null,focus:modelFocus.value}),
    mode==='agent'?'Agent 已进入成报流程':'程序简报已排队')
}
function saveText(record:Row){
  const r=record.content
  if(!r||!detail.value)return
  const body=[detail.value.name,(r.stats.from||'')+' 至 '+(r.stats.to||''),r.summary,'',
    ...r.findings.map((f:Row)=>f.text+' ['+f.evidence_ids.join(', ')+']'),
    '',...r.uncertainties,'',...r.next_actions,'',
    ...r.evidence.map((d:Row)=>'['+d.id+'] '+d.title+' '+d.url)].join('\n')
  const url=URL.createObjectURL(new Blob([body],{type:'text/plain;charset=utf-8'}))
  const anchor=document.createElement('a')
  anchor.href=url;anchor.download='专项情报-'+record.created_at.slice(0,10)+'.txt';anchor.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
}
const days=computed<Row[]>(()=>detail.value?.days||[])
const chart=computed(()=>{
  const entries=days.value.slice(0,21).reverse()
  return {animation:false,tooltip:{trigger:'axis',renderMode:'richText'},grid:{left:40,right:16,top:13,bottom:33},
    xAxis:{type:'category',data:entries.map(x=>x.day.slice(5)),axisLabel:{color:'#485753',hideOverlap:true}},
    yAxis:{type:'value',minInterval:1,axisLabel:{color:'#485753'},splitLine:{lineStyle:{color:'#dadfdc'}}},
    series:[{name:'归档材料',type:'bar',barMaxWidth:33,itemStyle:{color:'#187970',borderRadius:[4,4,0,0]},data:entries.map(x=>x.total)}]}
})
</script>

<template>
 <div class="campaign-desk">
  <div class="campaign-top">
    <div v-if="options" class="campaign-status"><Radio :size="16"/>{{options.collector_enabled?'联网巡查可用':'联网巡查已暂停'}} <span>· 北京时间</span></div>
    <button class="button primary" :disabled="!options" @click="newCampaign"><Plus :size="17"/>新建专项</button>
  </div>
  <p v-if="error" class="source-error">{{error}}</p>
  <section v-if="editor" class="panel campaign-create">
    <header class="panel-head"><h2>新建专项行动</h2><button class="text-button" :disabled="busy" @click="editor=false">取消</button></header>
    <form @submit.prevent="submit">
      <div class="campaign-templates" aria-label="专项模板">
        <button v-for="(template,key) in options?.templates||{}" :key="String(key)" type="button" :aria-pressed="form.template===key" @click="useTemplate(String(key))">
          <strong>{{template.label}}</strong><small>{{template.description}}</small>
        </button>
      </div>
      <div class="form-grid">
        <label>专项名称<input v-model.trim="form.name" required minlength="2" maxlength="80" placeholder="例如 城市公共交通服务跟进"></label>
        <label>主题关键词<input v-model="form.keywords" maxlength="160" placeholder="逗号分隔，填一个词即可"><small v-if="form.template==='cve'">可留空以查看所选官方源的高危及在野利用记录。</small></label>
        <label>开始日期<input v-model="form.start_date" type="date" required></label>
        <label>结束日期<input v-model="form.end_date" type="date" :min="form.start_date"><small>留空持续跟进。填写后包含所选结束日。</small></label>
        <label>每天巡查<select v-model.number="form.frequency"><option :value="1">一次 · 18:30</option><option :value="2">两次 · 09:30、18:30</option></select></label>
        <label>开始前回查<select v-model="form.history_mode"><option value="none">不回查</option><option value="date">从指定日期回查</option><option value="all">日前尽搜 · 本库与可访问档案</option></select></label>
        <label v-if="form.history_mode==='date'">历史起点<input v-model="form.history_start" type="date" required></label>
        <label v-if="form.sources.includes('steam')">Steam AppID<input v-model.number="form.steam_app_id" type="number" min="1" required placeholder="从 Steam 商店链接获得"></label>
      </div>
      <details class="campaign-source-picker" open>
        <summary>采集来源 · 已选 {{form.sources.length}} 项</summary>
        <div><label v-for="source in options?.sources||[]" :key="source.id"><input v-model="form.sources" type="checkbox" :value="source.id"><span>{{source.name}}<small>{{source.description}}</small></span></label></div>
      </details>
      <p v-if="form.history_mode!=='none'" class="muted">回查截至开始日前。设定未来日期时会在开始日安排回查。网页覆盖公开可访列表，带历史接口的来源会分批续查。</p>
      <button class="button primary" type="submit" :disabled="busy||!canCreate">创建专项</button>
    </form>
  </section>
  <div v-if="list.length" class="campaign-columns">
    <section class="panel campaign-list" aria-label="专项列表">
      <header class="panel-head"><h2>专项列表</h2><span class="muted">{{list.length}} 项</span></header>
      <button v-for="entry in list" :key="entry.id" :aria-pressed="selected===entry.id" @click="selected=entry.id">
        <strong>{{entry.name}}</strong><small>{{states[entry.state]}} · {{number(entry.materials)}} 条</small>
      </button>
    </section>

    <div v-if="detail" class="campaign-body">
      <TaskProgress v-if="pendingRun" :status="pendingRun.status" title="专项巡查"
        :detail="'已记录 '+(pendingRun.sources?.length || 0)+' 个来源的结果'"/>
      <TaskProgress v-if="pendingReport" :status="pendingReport.state" title="专项报告"
        :detail="pendingReport.step || (pendingReport.state==='running' ? '正在汇总专项材料' : '等待处理专项材料')"/>
      <section class="panel campaign-head">
        <div class="campaign-title"><div><p>{{options?.templates[detail.template]?.label}}</p><h2>{{detail.name}}</h2></div><span class="state-pill" :class="{healthy:detail.state==='active'}">{{states[detail.state]}}</span></div>
        <div class="campaign-meta"><span><CalendarDays :size="15"/>{{detail.start_date}} 至 {{detail.end_date||'长期跟进'}}</span><span><Radio :size="14"/>{{detail.times.join('、')}} 巡查</span><span><Layers3 :size="14"/>{{number(detail.total)}} 条材料</span></div>
        <div class="campaign-keywords"><span v-for="term in detail.terms" :key="term">{{term}}</span><span>{{detail.sources.length}} 个来源</span></div>
        <div class="campaign-actions">
          <button class="button primary compact" :disabled="busy||hasRunning||detail.state!=='active'||todayRuns>=detail.frequency" @click="run('regular')">立即巡查</button>
          <button v-if="detail.history_mode!=='none'" class="button compact" :disabled="busy||hasRunning||detail.paused||detail.state==='upcoming'" @click="run('history')">回查或续查</button>
          <button class="button compact" :disabled="busy" @click="pause"><Play v-if="detail.paused" :size="14"/><Pause v-else :size="14"/>{{detail.paused?'恢复':'暂停'}}</button>
          <button class="text-button" @click="editSchedule">调整计划</button>
        </div>
        <form v-if="editingSchedule" class="campaign-edit-schedule" @submit.prevent="saveSchedule">
          <label>结束日期，可留空<input v-model="scheduleEnd" type="date" :min="detail.start_date"></label>
          <label>每天巡查<select v-model.number="scheduleFrequency"><option :value="1">一次</option><option :value="2">两次</option></select></label>
          <button class="button compact" :disabled="busy">保存计划</button>
          <button class="text-button" type="button" @click="editingSchedule=false">取消</button>
        </form>
      </section>

      <nav class="desk-tabs campaign-tabs" aria-label="专项视图">
        <button :class="{active:tab==='days'}" @click="tab='days'">每日材料</button>
        <button :class="{active:tab==='runs'}" @click="tab='runs'">巡查覆盖<span v-if="hasRunning"> · 执行中</span></button>
        <button :class="{active:tab==='reports'}" @click="tab='reports'">专项情报<span v-if="reportBusy"> · 生成中</span></button>
      </nav>

      <template v-if="tab==='days'">
        <section v-if="days.length" class="panel campaign-volume">
          <div class="panel-head"><h2>材料发展</h2><span class="muted">最近 21 个有记录的日期</span></div>
          <Chart :option="chart"/>
          <div class="campaign-phases"><span v-for="phase in detail.breakdown" :key="phase.phase">{{phase.phase}} <b>{{phase.n}}</b></span></div>
        </section>
        <section class="panel campaign-materials">
          <div class="panel-head"><h2>每日材料</h2><span>{{number(total)}} 条</span></div>
          <div class="campaign-filters">
            <label>归档日<input v-model="day" type="date"></label><button v-if="day" class="text-button" @click="day=''">全部日期</button>
            <label class="campaign-search"><span>材料检索</span><input v-model.trim="q" type="search" maxlength="120" placeholder="查标题或正文"></label>
          </div>
          <div v-if="days.length" class="campaign-days">
            <button v-for="d in days.slice(0,12)" :key="d.day" :aria-pressed="day===d.day" @click="day=d.day"><time>{{d.day.slice(5)}}</time><b>{{d.total}} 条</b><small>{{d.source_count}} 个来源</small></button>
          </div>
          <article v-for="(item,index) in materialRows" :key="item.id" class="campaign-material">
            <h3 v-if="index===0 || materialRows[index-1]?.day!==item.day">{{item.day}}</h3>
            <small>{{item.phase}} · {{item.source_name}} · {{item.time_basis}} · 材料 #{{item.id}}</small>
            <a :href="item.url" target="_blank" rel="noopener noreferrer">{{item.title}} <ExternalLink :size="14"/></a>
            <p v-if="item.excerpt&&item.excerpt!==item.title">{{item.excerpt}}</p>
            <small v-if="item.raw_heat">{{item.raw_heat}}</small>
          </article>
          <div v-if="!materialRows.length" class="empty">{{detail.total?'当前筛选未匹配材料':'首批材料入库后会按日显示'}}</div>
          <div v-if="total>24" class="pager"><button class="button compact" :disabled="offset===0" @click="offset-=24">上一页</button><span>{{Math.floor(offset/24)+1}} / {{Math.ceil(total/24)}}</span><button class="button compact" :disabled="offset+24>=total" @click="offset+=24">下一页</button></div>
        </section>
      </template>

      <section v-if="tab==='runs'" class="panel campaign-coverage">
        <div class="panel-head"><h2>巡查覆盖</h2><span class="muted">{{detail.collector_enabled?'联网可用':'目前仅查本库'}}</span></div>
        <p class="muted">有巡查记录的日期和有材料的日期分别统计。日常巡查缺口按当前计划计算。</p>
        <div v-if="detail.coverage.length" class="campaign-days">
          <div v-for="d in detail.coverage.slice(0,14)" :key="d.day" :data-gap="(d.expected||0)>d.completed"><time>{{d.day}}</time><b>{{d.completed}} 完成 / {{d.runs}} 批次</b><small v-if="d.expected">{{d.expected}} 个计划时点已到</small><small v-else>计划时点未到</small></div>
        </div>
        <p v-if="detail.history_mode!=='none'" class="campaign-range"><b>历史范围</b> {{detail.history_start||'本库与来源可访问的最早资料'}} 至正式开始前。</p>
        <div class="campaign-checkpoints" v-if="detail.history.length"><span v-for="s in detail.history" :key="s.source_id">{{sourceName(s.source_id)}} · {{states[s.status]||s.status}}</span></div>
        <details v-for="(batch,index) in detail.runs" :key="batch.id" :open="index===0" class="campaign-run">
          <summary>{{batch.kind==='history'?'历史回查':'日常巡查'}} · {{date(batch.created_at,true)}} <b>{{states[batch.status]}}</b><small>新增 {{batch.added}} 条</small></summary>
          <p v-if="batch.error" class="source-error">{{batch.error}}</p>
          <div v-for="s in (batch.sources||[])" :key="s.source_id" class="campaign-run-source"><strong>{{sourceName(s.source_id)}}</strong><span>{{states[s.status]||s.status}} · 匹配 {{s.matched}} 条 · 新增 {{s.added}} 条</span><p>{{s.note}}</p></div>
        </details>
        <div v-if="!detail.runs.length" class="empty">尚无巡查批次</div>
      </section>

      <section v-if="tab==='reports'" class="panel campaign-reports">
        <div class="panel-head"><h2>专项情报</h2><span class="muted">{{options?.model_ready?'Agent 已配置':'可生成程序简报'}}</span></div>
        <div class="campaign-report-form">
          <div class="form-grid"><label>成报起点<input v-model="reportFrom" type="date"></label><label>成报终点<input v-model="reportTo" type="date" :min="reportFrom||undefined"></label></div>
          <p class="muted">日期留空时使用本专项的全部材料。Agent 按日选择代表证据，结合所选时段的完整统计撰写。</p>
          <label>研判重点，可留空<textarea v-model.trim="modelFocus" maxlength="350" rows="2" placeholder="例如 比较版本公告与热修说明中的主要变化"></textarea></label>
          <div class="campaign-actions">
            <button class="button" :disabled="busy||reportBusy||!detail.total||!reportPeriodValid" @click="report('rules')"><FileCheck2 :size="16"/>生成程序简报</button>
            <button class="button primary" :disabled="busy||reportBusy||!detail.total||!reportPeriodValid||!options?.model_ready" @click="report('agent')">调用 Agent 成报</button>
          </div>
        </div>
        <details v-for="(r,index) in detail.reports" :key="r.id" :open="index===0" class="campaign-report">
          <summary>{{r.mode==='agent'?'Agent 情报':'程序简报'}} · {{date(r.created_at,true)}} <b>{{states[r.state]||r.state}}</b><small>{{number(r.tokens)}} Token</small></summary>
          <p v-if="r.error" class="source-error">{{r.error}}</p>
          <div v-if="r.content" class="campaign-report-text">
            <h3>{{r.content.summary}}</h3>
            <p class="muted">{{r.content.stats.from}} 至 {{r.content.stats.to}} · {{r.content.stats.days}} 个有材料的日期 · {{r.content.stats.count}} 条材料</p>
            <p v-for="(f,i) in r.content.findings" :key="i">{{f.text}} <span class="muted">[{{f.evidence_ids.join(', ')}}]</span></p>
            <a v-for="d in r.content.evidence" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer">[{{d.id}}] {{d.source_name}} · {{d.title}} <ExternalLink :size="13"/></a>
            <details><summary>范围与后续建议</summary><p v-for="note in [...r.content.uncertainties,...r.content.next_actions]" :key="note">{{note}}</p></details>
            <button class="button compact" @click="saveText(r)">保存带引用的文本</button>
          </div>
        </details>
        <div v-if="!detail.reports.length" class="empty">尚无专项报告</div>
      </section>
    </div>
  </div>
  <div v-else-if="!editor&&!loading" class="panel campaign-empty">
    <FolderClock :size="35"/><h2>暂无专项行动</h2><p>建立选题与跟进时段，后续材料和报告会留在这个专项里。</p>
    <button class="button primary" :disabled="!options" @click="newCampaign">选择模板</button>
  </div>
 </div>
</template>
