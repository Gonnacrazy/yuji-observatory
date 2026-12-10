<script setup lang="ts">
import { computed,onMounted,onUnmounted,ref } from 'vue'
import { api,patch,post,date,type Row } from '../api'
import TaskProgress from './TaskProgress.vue'
const props=defineProps<{opinion?:boolean}>()
const emit=defineEmits<{message:[text:string];open:[id:number]}>()
const leads=ref<Row[]>([]), reports=ref<Row[]>([]), selected=ref<number[]>([])
const generated=ref<Row|null>(null)
const category=ref(''), onlyFlags=ref(false), query=ref(''), busy=ref(false)
function beijingToday() { return new Date(Date.now()+8*3600000).toISOString().slice(0,10) }
const today=ref(beijingToday())
const reportDay=ref(today.value)
const historyView=computed(()=>generated.value
  ? [generated.value,...reports.value.filter(r=>r.id!==generated.value?.id)].slice(0,20)
  : reports.value)
const visible=computed(()=>leads.value.filter(l=>(!category.value||l.category===category.value)&&(!onlyFlags.value||l.flagged)&&l.title.includes(query.value)))
async function load(){
 try{
  today.value=beijingToday()
  const kind=props.opinion?'opinion':'intelligence'
  const [history,items]=await Promise.all([api('/reports?kind='+kind),props.opinion?Promise.resolve([]):api('/intelligence')])
  reports.value=history;leads.value=items
  selected.value=selected.value.filter(id=>items.some((e:Row)=>e.id===id))
 }catch(e:any){emit('message',e.message)}
}
async function flag(e:Row){try{await patch('/intelligence/'+e.id+'/flag',{enabled:!e.flagged});await load()}catch(exc:any){emit('message',exc.message)}}
async function acknowledge(e:Row){try{await post('/intelligence/'+e.id+'/read',{document_id:e.latest_document,claim_id:e.latest_claim||0});await load()}catch(exc:any){emit('message',exc.message)}}
async function generate(){
  if (busy.value || (props.opinion && (!reportDay.value || reportDay.value>today.value))) return
  busy.value=true
  try {
    const report=await post('/reports/'+(props.opinion?'opinion':'intelligence'),
      props.opinion?{day:reportDay.value}:{event_ids:selected.value})
    if(props.opinion) generated.value=report
    await load()
    emit('message',report.cached?'已打开相同材料的存档报告':'报告已存档')
    document.getElementById('report-history')?.scrollIntoView({
      behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',
    })
  } catch(e:any) { emit('message',e.message) }
  finally { busy.value=false }
}
let timer:ReturnType<typeof setInterval>
onMounted(()=>{load();timer=setInterval(load,30000)})
onUnmounted(()=>clearInterval(timer))
</script>
<template>
<TaskProgress v-if="busy" status="running" :title="opinion ? '舆情观察报告' : '重点情报报告'"
  :detail="opinion ? '正在汇总所选日期的入库材料' : '正在提交所选线索，等待报告返回'"/>
<section v-if="!opinion" class="panel integration-form briefing-leads"><div class="panel-head"><h2>情报线索</h2><span class="badge">{{ leads.length }} 个事件</span></div>
<div class="filter-bar"><input v-model.trim="query" placeholder="查询情报标题" aria-label="查询情报标题"><select v-model="category" aria-label="情报方向"><option value="">全部方向</option><option v-for="c in ['社会公共影响','重大新闻','高影响恶意软件','重大网安事件']" :key="c">{{ c }}</option></select><button class="button compact" :aria-pressed="onlyFlags" :class="{selected:onlyFlags}" @click="onlyFlags=!onlyFlags">已设提示</button></div>
<div class="integration-body"><p class="muted">收录近七天材料中同时提及事件和影响范围的线索。站内提示关注原文回应、处置进展、更正和核验变化，勾选材料后可生成报告。</p>
<article v-for="e in visible" :key="e.id" class="lead-card"><div class="lead-head"><label><input type="checkbox" v-model="selected" :value="e.id" :aria-label="'选择 '+e.title" :disabled="!selected.includes(e.id)&&selected.length>=30"><span class="badge">{{ e.category }}</span></label><small><button v-if="e.unread" class="text-button" @click="acknowledge(e)">{{e.update_labels?.join('、')||'有更新'}} · 标为已读</button> {{ date(e.latest_at) }}</small></div>
<button class="event-title" @click="emit('open',e.id)">{{ e.title }}</button><p>{{ e.reasons.join(' · ') }}</p>
<div v-if="e.unread" class="briefing-updates"><a v-for="d in e.material_changes||[]" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer">{{d.kind}} · {{d.title}}</a><p v-for="c in e.claim_changes||[]" :key="c.id">核验更新 · {{c.statement}} · {{c.status}}</p></div>
<div class="lead-foot"><a v-for="d in e.evidence" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer">{{ d.source_name }} [{{ d.id }}] ↗</a><button class="text-button" @click="flag(e)">{{ e.flagged?'取消站内提示':'设为站内提示' }}</button></div></article>
<div v-if="!visible.length" class="empty">当前没有匹配的重点情报线索</div></div>
<div class="pager"><span>已选 {{ selected.length }} / 30 个事件</span><button class="button primary" :disabled="busy||!selected.length" @click="generate">{{ busy?'正在撰写…':'将所选线索形成报告' }}</button></div></section>
<section v-else class="panel briefing-date">
  <div class="folio-date" aria-hidden="true">
    <span>观察日期</span><strong>{{ reportDay.slice(8,10) || '—' }}</strong>
    <small>{{ reportDay ? reportDay.slice(0,7).replace('-', ' / ') : '待选择' }}</small>
  </div>
  <div class="date-work">
    <h2>生成舆情观察报告</h2>
    <p id="opinion-date-description">按北京时间汇总所选日期入库的材料，以规则整理成报。</p>
    <form @submit.prevent="generate">
      <label>观察日期<input v-model="reportDay" aria-describedby="opinion-date-description" type="date" :max="today" required :disabled="busy"></label>
      <button class="button primary" type="submit" :disabled="busy||!reportDay||reportDay>today">{{busy?'正在整理…':'生成观察报告'}}</button>
    </form>
  </div>
</section>
<section id="report-history" class="panel briefing-archive" aria-labelledby="archive-title">
  <header class="panel-head"><h2 id="archive-title">{{ opinion?'舆情观察存档':'重点情报存档' }}</h2><small>最近 {{historyView.length}} 份 / 最多 20 份</small></header>
  <div v-if="!historyView.length" class="archive-empty"><h3>尚无存档报告</h3><p>{{opinion?'选择观察日期并生成报告，即可在这里查阅。':'勾选情报线索并生成报告，即可在这里查阅。'}}</p></div>
  <details v-for="(r,i) in historyView" :key="r.id" :open="i===0" class="archive-entry">
    <summary><span class="entry-title">{{r.title}}</span><small>生成于 {{date(r.created_at)}} · {{r.content.mode==='llm'?'模型辅助':'规则整理'}} · {{r.tokens||0}} Token</small></summary>
    <article class="report-copy">
      <p v-if="r.content.summary" class="report-summary">{{r.content.summary}}</p>
      <section v-for="u in r.content.updates||[]" :key="u.title" class="briefing-updates"><h3>{{u.title}} · 变化</h3><a v-for="m in u.material" :key="m.id" :href="m.url" target="_blank" rel="noopener noreferrer">{{m.kind}} · {{m.title}}</a><p v-for="c in u.claims" :key="c.id">{{c.statement}} · {{c.status}}</p></section>
      <section v-if="r.content.findings?.length"><h3>主要发现</h3><ul><li v-for="(f,j) in r.content.findings" :key="j">{{f.text}} <small v-if="f.evidence_ids?.length">[{{f.evidence_ids.join(', ')}}]</small></li></ul></section>
      <section v-if="r.content.evidence?.length"><h3>引用材料</h3><a v-for="d in r.content.evidence" :key="d.id" class="record-link" :href="d.url" target="_blank" rel="noopener noreferrer">[{{d.id}}] {{d.title}} ↗</a></section>
      <section v-if="r.content.uncertainties?.length"><h3>待核实事项</h3><ul><li v-for="s in r.content.uncertainties" :key="s">{{s}}</li></ul></section>
    </article>
  </details>
</section>
</template>
<style scoped>
.briefing-date,.briefing-archive,.briefing-leads{background:#fffefa;border-radius:0;border-top:3px solid #172638;color:#172638}
.briefing-date{display:grid;grid-template-columns:minmax(110px,19%) 1fr;padding:0;overflow:hidden}
.folio-date{display:grid;align-content:center;justify-items:center;gap:4px;padding:18px 10px;background:#eeeae0;color:#6d472e;border-right:1px solid #d9d2c5}
.folio-date strong{font:normal clamp(40px,5vw,70px)/1 Georgia,serif;font-variant-numeric:tabular-nums}
.folio-date span,.folio-date small{font-size:12px}
.date-work{padding:clamp(16px,2.5vw,32px)}.date-work h2,.briefing-archive h2,.briefing-leads h2,.entry-title{font-family:var(--work-display),serif}
.date-work h2{font-size:24px;margin:0}.date-work p,.archive-empty p{font-size:13px;color:#526073;line-height:1.65}.date-work form{display:flex;align-items:flex-end;flex-wrap:wrap;gap:12px}.date-work label{display:grid;gap:5px;font-size:12px}.date-work input{min-height:38px;max-width:100%}
.briefing-archive{padding:0;overflow:hidden}.briefing-archive>.panel-head{padding:16px 20px}.briefing-archive small{color:#586476;font-variant-numeric:tabular-nums}
.archive-entry{border-top:1px solid #d7d8d0}.archive-entry summary{display:grid;grid-template-columns:1fr auto;gap:6px 12px;align-items:center;padding:16px 20px;cursor:pointer;list-style:none}
.archive-entry summary::-webkit-details-marker{display:none}.archive-entry summary::after{content:'＋';grid-column:2;grid-row:1 / span 2;color:#3159bf;font-size:20px}.archive-entry[open] summary::after{content:'−'}.archive-entry summary:focus-visible{outline:2px solid #3159bf;outline-offset:-3px}
.archive-entry summary small{grid-column:1}.entry-title{font-size:19px;line-height:1.5}.archive-entry[open] summary{background:#f4f2ea}
.report-copy{max-width:78ch;padding:12px clamp(16px,3vw,38px) 25px;line-height:1.85;overflow-wrap:anywhere}
.report-summary{padding-left:14px;border-left:3px solid #a97651}.report-copy h3,.archive-empty h3{font-size:15px;margin:18px 0 5px}.report-copy ul{margin:0;padding-left:1.3em}.report-copy li+li{margin-top:5px}.report-copy a{display:block;color:#3159bf}
.archive-empty{padding:8px 20px 20px;border-top:1px solid #d7d8d0}.briefing-leads .lead-card{border-radius:2px}
@media(max-width:600px){.briefing-date{grid-template-columns:72px minmax(0,1fr)}.folio-date{padding:8px}.date-work form{align-items:stretch}.date-work h2{font-size:19px}.archive-entry summary,.briefing-archive>.panel-head{padding:14px}}
</style>
