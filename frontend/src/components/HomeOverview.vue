<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUpRight, Bookmark, ChevronRight, Compass, FileStack, GitBranch, Inbox, ListOrdered, Radio, ShieldCheck } from 'lucide-vue-next'
import Chart from './Chart.vue'
import EventGraph from './EventGraph.vue'
import CoverageDesk from './CoverageDesk.vue'
import OperationsOverview from './OperationsOverview.vue'
import orbit from '../assets/observatory-orbit.svg'
import { date, number, type Row } from '../api'
import { themeColor } from '../eventThemes'

const props = defineProps<{
  dashboard: Row | null
  connected: boolean
  initialLoading: boolean
  revision: number
  pinned: number[]
  hidden: number[]
  change: (mode: 'add' | 'remove', ids: number[]) => Promise<void>
  sourceState: (source: Row) => string
}>()
const emit = defineEmits<{ open: [id: number]; navigate: [view: 'events' | 'sources' | 'graph'] }>()
const stats = computed(() => props.dashboard?.stats || {})
const events = computed<Row[]>(() => props.dashboard?.events?.slice(0, 7) || [])
const sources = computed<Row[]>(() => props.dashboard?.sources || [])
const latest = computed<Row[]>(() => props.dashboard?.latest?.slice(0, 5) || [])
const distribution = computed<Row[]>(() => props.dashboard?.distribution || [])
const trend = computed<Row[]>(() => props.dashboard?.trend || [])
const groups = computed(() => {
  const categories = sources.value.map(source => source.category || '其他来源')
  const names = new Set(['热点发现', '新闻资讯', '权威回应', ...categories])
  return Array.from(names, name => {
    const enabled = sources.value.filter(source => (source.category || '其他来源') === name && source.enabled)
    return { name, total: enabled.length, healthy: enabled.filter(healthy).length }
  })
})
function healthy(source: Row) {
  return source.enabled && source.status === 'healthy' && !source.stale && !source.content_stale
}
function count(value?: number) {
  return value == null ? '—' : number(value)
}

const tooltip = { backgroundColor: '#182b44', borderColor: '#394c64', textStyle: { color: '#fbf9f4' }, confine: true }
const trendOption = computed(() => ({
  animation: false, color: ['#446bc9'], tooltip: { ...tooltip, trigger: 'axis' },
  grid: { top: 16, left: 14, right: 15, bottom: 8, containLabel: true },
  xAxis: {
    type: 'category', boundaryGap: false, data: trend.value.map(item => item.bucket.slice(11) + ':00'),
    axisLabel: { color: '#526172', hideOverlap: true }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#b2bac3' } },
  },
  yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: '#d9dde0', type: 'dashed' } }, axisLabel: { color: '#526172' } },
  series: [{ name: '新增采集材料', type: 'line', showSymbol: true, symbolSize: 5, lineStyle: { width: 2.2 }, areaStyle: { color: '#7798db24' }, data: trend.value.map(item => item.count) }],
}))
const distributionOption = computed(() => ({
  animation: false, tooltip: { ...tooltip, trigger: 'item' },
  series: [{
    name: '事件主题', type: 'pie', radius: ['66%', '87%'], center: ['50%', '50%'],
    itemStyle: { borderColor: '#fffefa', borderWidth: 3 }, label: { show: false },
    data: distribution.value.map(item => ({ ...item, itemStyle: { color: themeColor(item.name) } })),
  }],
}))
</script>

<template>
  <div class="home-folio">
    <dl class="folio-metrics" aria-label="巡查指标">
      <div class="folio-feature">
        <img class="folio-orbit" :src="orbit" alt="" aria-hidden="true" />
        <dt><Compass :size="17" aria-hidden="true" />已发现事件</dt>
        <dd>{{ count(stats.events) }}<span v-if="stats.events != null">个</span></dd>
        <small><Bookmark :size="12" aria-hidden="true" />{{ stats.watched == null ? '关注数待读取' : number(stats.watched) + ' 个正在关注' }}</small>
      </div>
      <div class="folio-metric">
        <dt><FileStack :size="16" aria-hidden="true" />今日新增材料</dt>
        <dd>{{ count(stats.today_documents) }}<span v-if="stats.today_documents != null">条</span></dd>
        <small>{{ stats.documents == null ? '累计材料数待读取' : '累计 ' + number(stats.documents) + ' 条材料' }}</small>
      </div>
      <div class="folio-metric">
        <dt><Radio :size="16" aria-hidden="true" />有效来源</dt>
        <dd>{{ count(stats.healthy_sources) }}<span v-if="stats.enabled_sources != null">/ {{ number(stats.enabled_sources) }}</span></dd>
        <small>按检查状态与内容新鲜度计算</small>
      </div>
      <div class="folio-metric claims-metric">
        <dt><ShieldCheck :size="16" aria-hidden="true" />待核验主张</dt>
        <dd>{{ count(stats.pending_claims) }}<span v-if="stats.pending_claims != null">条</span></dd>
        <small>含待核验、证据不足及有冲突的主张</small>
      </div>
    </dl>

    <div class="folio-grid">
      <article class="folio-section folio-events">
        <header class="folio-head"><h2>热点事件</h2><button class="folio-action" @click="emit('navigate', 'events')">全部事件<ArrowUpRight :size="15" /></button></header>
        <div v-if="events.length" class="folio-columns"><span>事件 / 来源</span><span>单源最佳排名</span></div>
        <ol v-if="events.length" class="folio-ranking">
          <li v-for="(event, index) in events" :key="event.id">
            <button @click="emit('open', event.id)">
              <span class="folio-rank">{{ String(index + 1).padStart(2, '0') }}</span>
              <span class="folio-copy"><strong>{{ event.title }}</strong><small><i :style="{background: themeColor(event.category)}" />{{ event.category }}<span v-if="event.source_names"> / {{ event.source_names }}</span></small></span>
              <span class="folio-best">{{ event.best_rank ? '#' + event.best_rank : '—' }}</span>
            </button>
          </li>
        </ol>
        <div v-else class="folio-empty"><ListOrdered :size="26" /><p>{{ initialLoading ? '正在连接采集服务…' : dashboard ? '当前展示范围内没有事件' : '等待采集服务连接' }}</p><small v-if="dashboard && connected">可调整上方事件展示范围</small></div>
        <p class="folio-foot">排名取单个来源的最佳榜位，各平台热度分别计算。</p>
      </article>

      <article class="folio-section folio-graph">
        <header class="folio-head"><h2>近期事件关系</h2><button class="folio-action" @click="emit('navigate', 'graph')">完整星图<ArrowUpRight :size="15" /></button></header>
        <EventGraph v-if="dashboard?.graph" :graph="dashboard.graph" :pinned="pinned" :hidden="hidden" :change="change" compact @open="emit('open', $event)" @expand="emit('navigate', 'graph')" />
        <div v-else class="folio-empty"><GitBranch :size="26" /><p>{{ dashboard ? '当前数据未包含关系星图' : '等待关系数据' }}</p></div>
      </article>

      <OperationsOverview v-if="connected" :revision="revision" class="folio-operations"/>

      <article class="folio-section folio-trend">
        <header class="folio-head"><h2>采集运行趋势</h2><span class="folio-context">近 24 小时</span></header>
        <template v-if="trend.length"><div class="folio-chartkey"><i />新增材料 / 小时</div><Chart :option="trendOption" /></template>
        <div v-else class="folio-empty"><Radio :size="26" /><p>暂时没有采集记录</p></div>
        <p class="folio-foot">按实际入库时间统计，启动前没有历史曲线。</p>
      </article>

      <article class="folio-section folio-sources">
        <header class="folio-head"><h2>来源状态</h2><button class="folio-action" @click="emit('navigate', 'sources')">管理来源<ArrowUpRight :size="15" /></button></header>
        <template v-if="sources.length">
          <dl class="folio-groups"><div v-for="g in groups" :key="g.name"><dt>{{ g.name }}</dt><dd>{{ g.healthy }}<small> / {{ g.total }}</small></dd></div></dl>
          <p class="folio-caption">正常来源 / 已启用来源</p>
          <ul class="folio-source-list"><li v-for="source in sources.slice(0, 5)" :key="source.id"><span>{{ source.name }}</span><small :class="{ healthy: healthy(source), error: source.enabled && source.status === 'error' }"><i />{{ sourceState(source) }}</small></li></ul>
        </template>
        <div v-else class="folio-empty"><Radio :size="26" /><p>暂无来源检查结果</p></div>
      </article>

      <article class="folio-section folio-distribution">
        <header class="folio-head"><h2>事件主题分布</h2><span class="folio-context">规则分类</span></header>
        <div v-if="distribution.some(item => item.value > 0)" class="folio-split">
          <div class="folio-donut"><Chart :option="distributionOption" /><div><strong>{{ count(stats.events) }}</strong><small>事件总量</small></div></div>
          <dl class="folio-key"><div v-for="item in distribution" :key="item.name"><dt><i :style="{background: themeColor(item.name)}" />{{ item.name }}</dt><dd>{{ number(item.value) }}</dd></div></dl>
        </div>
        <div v-else class="folio-empty"><GitBranch :size="26" /><p>暂无可统计的事件主题</p></div>
      </article>

      <article class="folio-section folio-latest">
        <header class="folio-head"><h2>最新入库</h2><span v-if="dashboard?.latest" class="folio-context">{{ number(dashboard.latest.length) }} 条</span></header>
        <ol v-if="latest.length" class="folio-stream"><li v-for="item in latest" :key="item.id"><button :title="item.title" @click="emit('open', item.event_id)"><span><strong>{{ item.title }}</strong><small>{{ item.source_name }} · {{ date(item.collected_at) }} 入库</small></span><ChevronRight :size="15" /></button></li></ol>
        <div v-else class="folio-empty"><Inbox :size="26" /><p>等待数据入库</p></div>
      </article>
    </div>
    <CoverageDesk v-if="connected" />
  </div>
</template>
<style scoped>
.home-folio {
  --folio-ink: #1a2c42;
  --folio-muted: #566272;
  --folio-blue: #345caf;
  --folio-line: #d6d7d3;
  --folio-paper: #fffefa;
  --folio-copper: #97552e;
  --folio-display: 'STIX Two Text', Georgia, 'Songti SC', 'Noto Serif CJK SC', 'SimSun', serif;
  --folio-chinese: var(--work-display);
  container-type: inline-size;
  color: var(--folio-ink);
}
.home-folio ::selection { background: #cbdaf7; color: #182a46; }
.home-folio button:focus-visible { outline: 2px solid #4f78d3; outline-offset: -3px; }
.folio-metrics { margin: 0 0 22px; display: grid; grid-template-columns: minmax(0, 1.85fr) repeat(3, minmax(0, 1fr)); border: 1px solid var(--folio-line); border-radius: 12px; overflow: hidden; background: var(--folio-paper); }
.folio-metrics > div { min-width: 0; display: flex; flex-direction: column; justify-content: center; }
.folio-metrics dt { display: flex; align-items: center; gap: 7px; font-weight: 650; line-height: 1.45; font-size: 14px; }
.folio-metrics dd { margin: 7px 0; font-family: var(--folio-display); font-variant-numeric: lining-nums tabular-nums; font-weight: 500; letter-spacing: -.035em; line-height: 1.02; overflow-wrap: anywhere; }
.folio-metrics dd > span { display: inline-block; margin-left: 5px; font: 500 13px/1.3 system-ui, sans-serif; color: var(--folio-muted); letter-spacing: 0; }
.folio-metrics small { font-size: 12px; line-height: 1.55; }
.folio-feature { position: relative; isolation: isolate; overflow: hidden; padding: 22px 24px; min-height: 146px; background: #182b44; color: #fbf9f1; }
.folio-feature dt { color: #e3eafa; }
.folio-feature dt svg { color: #b4c8e7; }
.folio-feature dd { font-size: clamp(50px, 5.5cqi, 73px); text-shadow: 0 2px 12px #172b47; }
.folio-feature dd > span, .folio-feature small { color: #e2e9f5; }
.folio-feature small { display: flex; align-items: center; gap: 6px; }
.folio-feature small svg { color: #ebc298; }
.folio-orbit { position: absolute; z-index: -1; pointer-events: none; width: 69%; max-width: 345px; height: 122%; right: -6%; top: -10%; object-fit: cover; object-position: 68% center; mask-image: linear-gradient(90deg, transparent, #000 25%); }
.folio-metric { padding: 20px clamp(13px, 1.8cqi, 26px); }
.folio-metric + .folio-metric { border-left: 1px solid var(--folio-line); }
.folio-metric dt svg { color: var(--folio-blue); flex: none; }
.folio-metric dd { color: var(--folio-ink); font-size: clamp(33px, 3.8cqi, 53px); }
.folio-metric small { color: var(--folio-muted); }
.claims-metric dt svg { color: var(--folio-copper); }

.folio-grid { display: grid; grid-template-columns: minmax(0, 1.14fr) minmax(0, 1fr); gap: 18px; margin-bottom: 22px; align-items: stretch; }
.folio-operations { grid-column:1/-1; margin:0; }
.folio-section { display: flex; flex-direction: column; min-width: 0; background: var(--folio-paper); border: 1px solid var(--folio-line); border-radius: 12px; overflow: hidden; }
.folio-head { min-height: 62px; display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 0 21px; border-bottom: 1px solid var(--folio-line); }
.folio-head h2 { margin: 0; color: var(--folio-ink); font: 700 clamp(19px, 2cqi, 25px)/1.35 var(--folio-chinese); letter-spacing: .015em; }
.folio-action { display: inline-flex; align-items: center; justify-content: center; gap: 5px; min-height: 44px; color: var(--folio-blue); font-size: 12px; font-weight: 650; white-space: nowrap; }
.folio-action:hover { color: #18376f; text-decoration: underline; text-underline-offset: .24em; }
.folio-context, .folio-columns, .folio-caption, .folio-chartkey { color: var(--folio-muted); font-size: 12px; }
.folio-columns { display: flex; justify-content: space-between; padding: 10px 22px 8px; font-weight: 600; }
.folio-ranking, .folio-stream, .folio-source-list { list-style: none; padding: 0; margin: 0; }
.folio-ranking { padding: 0 20px; }
.folio-ranking li + li, .folio-stream li + li, .folio-source-list li + li { border-top: 1px solid #e4e5df; }
.folio-ranking button, .folio-stream button { width: 100%; text-align: left; color: var(--folio-ink); }
.folio-ranking button { display: grid; grid-template-columns: 29px minmax(0, 1fr) auto; align-items: baseline; gap: 10px; padding: 10px 2px; }
.folio-ranking button:hover .folio-copy strong, .folio-stream button:hover strong { color: var(--folio-blue); text-decoration: underline; text-underline-offset: .22em; }
.folio-rank { color: #58697c; font: italic 500 20px/1 var(--folio-display); font-variant-numeric: lining-nums tabular-nums; }
.folio-ranking li:nth-child(-n+3) .folio-rank { color: var(--folio-copper); }
.folio-copy, .folio-stream button > span { min-width: 0; }
.folio-copy strong, .folio-stream strong { display: block; overflow-wrap: anywhere; font-size: 14px; line-height: 1.52; font-weight: 650; }
.folio-copy small, .folio-stream small { display: block; color: var(--folio-muted); font-size: 12px; line-height: 1.5; margin-top: 3px; overflow-wrap: anywhere; }
.folio-copy small i, .folio-key i { display: inline-block; width: 7px; height: 7px; flex: none; margin-right: 6px; border-radius: 50%; box-shadow: inset 0 0 0 1px #182b4420; }
.folio-best { color: var(--folio-muted); font: 500 14px/1.4 'Courier New', monospace; }
.folio-foot { margin: auto 0 0; padding: 10px 21px; border-top: 1px solid var(--folio-line); font-size: 12px; line-height: 1.55; color: var(--folio-muted); background: #f6f5ee; }
.folio-empty { min-height: 145px; flex: 1; display: grid; justify-items: center; align-content: center; gap: 8px; padding: 24px 16px; color: var(--folio-muted); text-align: center; }
.folio-empty > svg { color: #7185a2; }
.folio-empty p { margin: 0; color: #344961; font-size: 14px; }
.folio-empty small { font-size: 12px; }

.folio-graph :deep(.star-compact), .folio-graph :deep(.star-main), .folio-graph :deep(.star-map) { display: flex; flex: 1; flex-direction: column; }
.folio-graph :deep(.star-main) { padding: 12px; }
.folio-graph :deep(.star-map) { background: #182941; border-color: #364a65; border-radius: 7px; }
.folio-graph :deep(.star-map::before) { background: radial-gradient(circle, #9cbbec4d .8px, transparent 1px); background-size: 22px 22px; }
.folio-graph :deep(.star-map::after) { opacity: .22; }
.folio-graph :deep(.star-map .chart) { flex: 1 0 235px; height: auto; }
.folio-graph :deep(.star-empty) { color: #e2e9f6; flex: 1; min-height: 260px; }
.folio-graph :deep(.star-empty p), .folio-graph :deep(.star-empty svg) { color: #dae5fb; }
.folio-graph :deep(.star-summary span), .folio-graph :deep(.star-map-actions button) { background: #203550ed; border-color: #526987; color: #e7eef9; }
.folio-graph :deep(.star-summary b) { color: #f1d7b6; }
.folio-graph :deep(.atlas-legend) { margin-top: auto; background: #1d304a; border-color: #415773; color: #e2e9f5; }

.folio-trend > :deep(.chart) { width: calc(100% - 22px); height: 210px; margin: 0 auto 10px; }
.folio-chartkey { display: flex; align-items: center; gap: 7px; margin: 15px 21px 3px; }
.folio-chartkey i { width: 15px; height: 2px; background: #446bc9; }
.folio-groups { display: grid; grid-template-columns: repeat(auto-fit, minmax(75px, 1fr)); row-gap: 10px; margin: 17px 21px 0; }
.folio-groups > div + div { border-left: 1px solid var(--folio-line); padding-left: 15px; }
.folio-groups dt { font-size: 12px; color: var(--folio-muted); }
.folio-groups dd { margin: 3px 0 0; font: 26px/1.1 var(--folio-display); color: var(--folio-ink); font-variant-numeric: tabular-nums; }
.folio-groups dd small { font-size: 15px; color: var(--folio-muted); }
.folio-caption { margin: 10px 21px; }
.folio-source-list { padding: 0 21px 10px; }
.folio-source-list li { display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 31px; font-size: 13px; }
.folio-source-list small { display: flex; align-items: center; gap: 6px; color: var(--folio-muted); white-space: nowrap; font-size: 12px; }
.folio-source-list i { border: 1px solid currentColor; width: 6px; height: 6px; border-radius: 50%; }
.folio-source-list .healthy { color: #2e6857; }
.folio-source-list .healthy i, .folio-source-list .error i { background: currentColor; }
.folio-source-list .error { color: #9d4138; }
.folio-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(105px, .7fr); gap: 14px; align-items: center; padding: 16px 21px; flex: 1; }
.folio-donut { min-width: 0; position: relative; }
.folio-donut :deep(.chart) { width: 100%; height: 180px; }
.folio-donut > div:last-child { position: absolute; inset: 0; display: grid; place-content: center; gap: 3px; text-align: center; pointer-events: none; }
.folio-donut strong { font: 500 clamp(20px, 2.5cqi, 35px)/1.1 var(--folio-display); }
.folio-donut small { font-size: 12px; color: var(--folio-muted); }
.folio-key { margin: 0; }
.folio-key > div { display: flex; justify-content: space-between; gap: 8px; padding: 6px 0; border-bottom: 1px solid #e4e5df; font-size: 12px; }
.folio-key dd { margin: 0; font-variant-numeric: tabular-nums; }
.folio-stream { padding: 4px 21px 10px; }
.folio-stream button { display: flex; justify-content: space-between; gap: 10px; align-items: center; padding: 10px 0; }
.folio-stream strong { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.folio-stream button > svg { flex-shrink: 0; color: #6d809b; }

@media (prefers-reduced-motion: no-preference) {
  .folio-orbit { animation: folio-orbit-settle 660ms cubic-bezier(.16,1,.3,1) both; }
  @keyframes folio-orbit-settle { from { opacity: .6; transform: translateX(7px) rotate(2deg); } to { opacity: 1; transform: none; } }
}
@container (max-width: 875px) {
  .folio-metrics { grid-template-columns: minmax(0, 1.65fr) repeat(3, minmax(0, 1fr)); }
  .folio-feature { padding-inline: 18px; }
  .folio-head { margin-inline: 15px; }
  .folio-ranking, .folio-stream, .folio-source-list { padding-inline: 15px; }
  .folio-grid { gap: 12px; }
  .folio-groups { margin-inline: 15px; }
}
@container (max-width: 690px) {
  .folio-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .folio-feature { grid-column: 1 / -1; min-height: 126px; padding: 15px 18px; }
  .folio-orbit { width: 58%; height: 145%; top: -21%; right: 0; object-position: center; }
  .folio-feature dd { font-size: 52px; }
  .folio-metrics > .folio-metric { justify-content: flex-start; padding: 14px 12px; }
  .folio-metric dd { font-size: 31px; }
  .folio-grid { grid-template-columns: minmax(0, 1fr); }
  .folio-head { min-height: 55px; }

}
@container (max-width: 420px) {
  .folio-metrics { margin-bottom: 14px; }
  .folio-metric { padding: 12px 8px; }
  .folio-metric dt { font-size: 13px; gap: 4px; }
  .folio-metric dt svg { display: none; }
  .folio-metric small { font-size: 12px; }
  .folio-split { padding-inline: 14px; gap: 10px; }
  .folio-ranking button { gap: 5px; grid-template-columns: 26px minmax(0, 1fr) auto; }
  .folio-groups > div + div { padding-left: 8px; }
}
</style>
