<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import HistoryDesk from './HistoryDesk.vue'
import { api, post, patch, date, type Row } from '../api'
import { Radio, Smartphone, QrCode, RefreshCw, FileText, Send, X, ShieldCheck, Pause, Play, AlertTriangle } from 'lucide-vue-next'
const props = defineProps<{ mode: string; revision:number }>()
const emit = defineEmits<{ message: [text: string]; open:[id:number]; changed:[]; }>()
const platforms = ref<Row | null>(null)
const channels = ref<Row | null>(null)
const pane=ref('samples'), selectedJob=ref('')
function showJob(id:string){selectedJob.value=id;pane.value='samples'}
const focus = ref<Row[]>([])
const login = ref<Row | null>(null)
const pin = ref('')
const platform = ref('xhs')
const engine = ref('mediacrawler')
const terms = ref('')
const maximum = ref(15)
const articleUrl = ref('')
const busy = ref(false)
let timer: ReturnType<typeof setInterval>
let loading = false, reloadPending = false
async function load() {
  if (loading) { reloadPending=true;return }
  loading = true
  try {
    if (props.mode === 'platforms' && pane.value==='setup') { platforms.value=await api('/platforms');focus.value=(await api('/focus')).events }
    if (props.mode === 'messages') {
      channels.value = await api('/channels')
      if (login.value && !['confirmed','failed','expired','binded_redirect','verify_code_blocked'].includes(login.value.status)) login.value = await api('/channels/login/'+login.value.id)
    }
  } catch (e: any) { emit('message', e.message) } finally { loading = false;if(reloadPending){reloadPending=false;void load()} }
}
async function act(fn: () => Promise<any>) {
  busy.value = true
  try { await fn(); await load() } catch (e: any) { emit('message',e.message) } finally { busy.value = false }
}
async function bind(provider: string) { await act(async () => {
  if (login.value && !['confirmed','expired','failed'].includes(login.value.status)) await api('/channels/login/'+login.value.id, {method:'DELETE'})
  login.value = await post('/channels/'+provider+'/login'); pin.value = ''
}) }
async function cancelLogin() { if (login.value) await act(async () => { await api('/channels/login/'+login.value!.id,{method:'DELETE'});login.value=null }) }
async function disconnect(ch: Row) { await act(() => api('/channels/'+ch.id,{method:'DELETE'})) }
async function toggle(ch: Row) { await act(() => patch('/channels/'+ch.id,{enabled:!ch.enabled})) }
async function crawl() { await act(async () => { await post('/platforms/'+platform.value+'/crawl',{keywords:terms.value,maximum:maximum.value,engine:engine.value});pane.value='jobs';emit('message','采样已启动；若出现登录二维码，请使用对应平台扫码') }) }
async function article() { await act(async () => { await post('/platforms/wechat/articles',{url:articleUrl.value});articleUrl.value='';emit('message','公众号文章已加入巡查，正在尝试获取正文') }) }
function state(s: string) { return ({wait:'等待扫码',starting:'正在获取二维码',scaned:'已扫码，请在手机确认',confirmed:'已绑定，请在手机发送“帮助”',expired:'二维码已过期',failed:'绑定失败',need_verifycode:'请输入手机上显示的验证码',confirmed_but_need_verifycode:'需要手机验证码',connected:'连接正常',reconnecting:'等待重连',revoked:'已解除',paused:'已暂停',running:'采样中',waiting:'排队中',completed:'采样完成',partial:'已保留部分材料',empty:'未获得新增',interrupted:'已中断',cancelled:'已取消'} as Row)[s] || s }
watch(platform, value => { engine.value = value === 'wb' ? 'web' : 'mediacrawler' })
watch([()=>props.mode,pane],load)
onMounted(() => { load();timer=setInterval(load,5000) })
onUnmounted(() => clearInterval(timer))
</script>
<template>
  <template v-if="mode === 'platforms'">
    <div class="desk-tabs"><button v-for="tab in [{id:'samples',label:'采样结果'},{id:'setup',label:'发起采样'},{id:'jobs',label:'任务记录'}]" :key="tab.id" :class="{active:pane===tab.id}" @click="pane=tab.id">{{tab.label}}</button></div>
    <HistoryDesk v-if="pane==='samples'||pane==='jobs'" :key="pane" :kind="pane==='jobs'?'jobs':'samples'" :job="pane==='samples'?selectedJob:''" :revision="revision" @open="emit('open',$event)" @message="emit('message',$event)" @changed="emit('changed')" @clear-job="selectedJob=''" @show-job="showJob"/>
    <template v-if="pane==='setup'"><div class="notice"><Radio :size="18" />每次5—30条，单并发。网页方式复用平台登录状态；需要登录或验证码时，在弹出的独立浏览器完成，然后点击任务中的“继续采样”。</div>
    <section class="panel integration-form"><div class="panel-head"><h2>小红书 / 微博 / 抖音 · 专题采样</h2><span class="state-pill" :class="{healthy:platforms?.installed}">{{ platforms?.installed ? '独立环境已安装' : '尚未安装浏览器环境' }}</span></div><form class="integration-body" @submit.prevent="crawl"><div class="form-grid"><label>采样平台<select v-model="platform"><option value="xhs">小红书</option><option value="wb">微博</option><option value="dy">抖音</option></select></label><label>采样方式<select v-model="engine"><option value="web">正常网页采样（备选）</option><option value="mediacrawler">MediaCrawler适配器（已修复网络配置）</option></select></label><label>最多采样条数<input type="number" v-model.number="maximum" min="5" max="30" /></label></div><label>重点检索词（1—3个，以英文逗号分隔）<input v-model="terms" maxlength="100" required placeholder="输入一个具体事件、品牌或主体" /></label><div class="focus-suggestions"><span>重点线索：</span><button v-for="e in focus.slice(0,4)" :key="e.id" type="button" @click="terms=e.title.slice(0,80)">{{ e.title }}</button></div><div class="notice">成功扫码并取得过材料后，可开启自动专题采样；每个平台每2小时检查一次，每天最多6次，每次15条，跟随全局采集开关。</div><div class="coverage-list"><label v-for="profile in platforms?.profiles" :key="profile.platform" class="checkbox-label"><input type="checkbox" :checked="profile.auto_enabled" @change="act(()=>patch('/platforms/'+profile.platform+'/auto',{enabled:!profile.auto_enabled}))" />{{ platforms?.platforms[profile.platform] }}自动采样</label></div><button class="button primary" :disabled="busy || !platforms?.installed" type="submit">启动限量采样</button></form></section>
    <section class="panel integration-form"><div class="panel-head"><h2>微信公众号 · 指定文章巡查</h2><span class="badge">真实原文，不冒充全平台搜索</span></div><form class="integration-body" @submit.prevent="article"><p class="muted">粘贴公众号文章原文链接，保存正文并每30分钟检查变化。此任务跟随全局定时采集开关。</p><label>文章链接<input v-model="articleUrl" type="url" required placeholder="https://mp.weixin.qq.com/s/…" /></label><button type="submit" class="button" :disabled="busy">加入文章巡查</button><div v-for="t in platforms?.targets" :key="t.id" class="target-row"><a :href="t.url" target="_blank" rel="noopener noreferrer">{{ t.url }}</a><span class="state-pill">{{ t.status }}</span><small>{{ t.error || date(t.last_checked) }}</small><button v-if="t.enabled" type="button" class="text-button" @click="act(()=>api('/platforms/wechat/articles/'+t.id,{method:'DELETE'}))">停用</button></div></form></section>
    </template>
  </template>
  <template v-if="mode === 'messages'">
    <div class="notice"><ShieldCheck :size="18" />接入微信 iLink 和 QQ 官方扫码连接器，无需填写公众号开发参数。扫码确认后，在手机会话先发送“帮助”；仅接受扫码绑定者的明确指令。</div>
    <div class="channel-grid"><section class="panel integration-form"><div class="panel-head"><h2><Smartphone :size="18" />微信扫码会话</h2><span class="badge">iLink Bot</span></div><div class="integration-body"><p>扫码绑定后发送“舆论”获取今日观察，发送“情报”触发撰写。发送“订阅”开启每日9点推送。</p><button class="button primary" :disabled="busy" @click="bind('wechat')"><QrCode :size="16" />生成微信绑定二维码</button></div></section><section class="panel integration-form"><div class="panel-head"><h2><Smartphone :size="18" />QQ扫码会话</h2><span class="badge">官方 QQ Bot 连接器</span></div><div class="integration-body"><p>扫码绑定官方机器人后支持私聊“舆论”和“情报”。QQ 主动推送受平台策略限制，目前采用指令回复。</p><button class="button" :disabled="busy" @click="bind('qq')"><QrCode :size="16" />生成QQ绑定二维码</button></div></section></div>
    <section v-if="login" class="panel integration-form"><div class="panel-head"><h2>{{ login.provider === 'wechat' ? '微信' : 'QQ' }} · {{ state(login.status) }}</h2><button class="icon-button" title="取消绑定流程" @click="cancelLogin"><X :size="18" /></button></div><div class="integration-body"><div v-if="login.qr && !['confirmed','expired','failed'].includes(login.status)" class="qr-box"><img :src="login.qr" alt="手机扫码绑定会话" /><p>使用手机{{ login.provider === 'wechat' ? '微信' : 'QQ' }}扫描并确认</p></div><p v-if="login.error" class="source-error">{{ login.error }}</p><form v-if="login.status.includes('need_verifycode')" class="form-grid" @submit.prevent="act(()=>post('/channels/login/'+login!.id+'/pin',{pin}))"><label>手机验证码<input v-model="pin" type="password" inputmode="numeric" pattern="[0-9]{4,8}" required autocomplete="one-time-code" /></label><button class="button" type="submit">提交验证码</button></form><div v-if="login.status === 'confirmed'" class="notice">绑定成功。请在手机向这个会话发送“帮助”或“舆论”，获取可用于回复的会话上下文。</div></div></section>
    <section class="panel integration-form"><div class="panel-head"><h2>已绑定通道</h2><span class="muted">凭据加密保存在 Windows</span></div><div class="integration-body"><article v-for="ch in channels?.channels" :key="ch.id" class="channel-row"><div><strong>{{ ch.display_name }}</strong><small>{{ state(ch.status) }} · 最近活动 {{ date(ch.last_activity) }}</small><p v-if="ch.last_error" class="source-error">{{ ch.last_error }}</p><p v-for="s in ch.sessions" :key="s.id" class="muted">会话 {{ s.peer_id }} · {{ s.subscribed ? '已订阅每日观察' : '按需回复' }}</p></div><button v-if="ch.status !== 'revoked'" class="button compact" @click="toggle(ch)"><Pause v-if="ch.enabled" :size="14" /><Play v-else :size="14" />{{ ch.enabled ? '暂停' : '恢复' }}</button><button v-if="ch.status !== 'revoked'" class="text-button" @click="disconnect(ch)">解除绑定</button></article><div v-if="!channels?.channels?.length" class="empty"><Smartphone :size="30" /><p>等待第一次扫码绑定</p></div></div></section>
    <section class="panel"><div class="panel-head"><h2>消息提交记录</h2><span class="muted">平台接收不等于手机已送达</span></div><div class="table-scroll"><table><thead><tr><th>时间 / 会话</th><th>指令</th><th>状态</th><th>错误</th></tr></thead><tbody><tr v-for="m in channels?.outbox" :key="m.id"><td>{{ date(m.created_at) }} / {{ m.peer_id }}</td><td>{{ m.command }}</td><td>{{ m.status === 'submitted' ? '已提交平台' : '失败' }}</td><td>{{ m.error || '—' }}</td></tr></tbody></table></div></section>
  </template>
</template>
