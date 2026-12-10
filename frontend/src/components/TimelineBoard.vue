<script setup lang="ts">
import { computed, ref } from 'vue'
import { CalendarDays, ExternalLink, FileCheck2, Files, MoveHorizontal } from 'lucide-vue-next'
import Chart from './Chart.vue'
import { date, type Row } from '../api'

const props=defineProps<{event:Row}>()
const picked=ref<number|null>(null)
const research=computed(()=>props.event.research||{})
const steps=computed<Row[]>(()=>research.value.milestones||[])
const current=computed(()=>steps.value.find(step=>step.id===picked.value) || steps.value[0])
const trend=computed(()=>research.value.trend||[])
const option=computed(()=>({
  animation:false,tooltip:{trigger:'axis',renderMode:'richText'},
  grid:{left:33,right:12,top:12,bottom:34},
  xAxis:{type:'category',data:trend.value.map((r:Row)=>r.day.slice(5)),axisLabel:{color:'#afc3be',hideOverlap:true}},
  yAxis:{type:'value',minInterval:1,splitLine:{lineStyle:{color:'#374741'}},axisLabel:{color:'#afc3be'}},
  series:[{name:'有发布日期的材料组',type:'bar',data:trend.value.map((r:Row)=>r.count),barMaxWidth:32,itemStyle:{color:'#94dfc0'}}]
}))
</script>
<template>
 <section class="evidence-timeline" aria-label="事件证据时间线">
  <header><div><h3><CalendarDays :size="17"/>事件进展</h3><p>{{steps.length}} 项报道或进展线索 · {{event.documents.length}} 条材料</p></div><span><MoveHorizontal :size="16"/>从左向右浏览</span></header>
  <div v-if="steps.length" class="milestone-rail">
    <button v-for="n in steps" :key="n.id" class="milestone" :aria-pressed="current?.id===n.id" @click="picked=n.id">
      <time>{{date(n.stamp,true,n.date_only)}}</time>
      <i/><span>{{n.kind}}</span><strong>{{n.title}}</strong><small>{{n.first_seen_group?'含首条入库线索 · ':''}}{{n.documents.length}} 条材料</small>
    </button>
  </div>
  <div v-else class="empty">当前事件没有证据材料</div>
  <section v-if="current" class="milestone-proof">
    <header><div><h3><FileCheck2 :size="17"/>{{current.title}}</h3><p>{{current.published_at?'原文发布 '+date(current.published_at,true,current.date_only):'发布时间未提供'}} · 首次入库 {{date(current.first_seen,true)}}</p></div><span class="badge">{{current.kind}}</span></header>
    <p class="muted" v-if="current.basis">{{current.basis}}</p>
    <a v-for="d in current.documents" :key="d.id" :href="d.url" target="_blank" rel="noopener noreferrer"><ExternalLink :size="14"/><span>{{d.title}}<small>{{d.source_name}}<template v-if="d.credit"> · 署名来源 {{d.credit}}</template> · 材料 #{{d.id}}</small></span></a>
  </section>
  <p class="muted milestone-note">按可用的发布时间排列，缺少发布时间时使用入库时间。进展类型由文字线索提示。</p>
 </section>
 <section class="event-focus">
  <header><h3><Files :size="18"/>讨论焦点</h3><p>按文本线索归类，同一材料组可命中多个焦点。</p></header>
  <div class="frame-grid">
    <details v-for="f in research.frames||[]" :key="f.label"><summary>{{f.label}} <span>{{f.sample_count}} 组</span></summary>
      <a v-for="item in f.examples" :key="item.id" :href="item.url" target="_blank" rel="noopener noreferrer"><strong>{{item.excerpt}}</strong><small>{{item.source_name}} · #{{item.id}}</small></a>
    </details>
  </div>
  <p v-if="!research.frames?.length" class="muted">现有文字材料未形成可展示的焦点。</p>
 </section>
 <section v-if="trend.length||research.missing_publication" class="event-attention">
  <header><h3>带日期的报道量</h3><span v-if="research.missing_publication">{{research.missing_publication}} 组无发布时间</span></header>
  <Chart v-if="trend.length" :option="option"/>
  <p v-if="!trend.length" class="muted">当前材料缺少可用于绘图的发布时间。</p>
  <p v-else class="muted">图中为本库观测到的材料组，横轴列出有记录的日期。</p>
 </section>
</template>
