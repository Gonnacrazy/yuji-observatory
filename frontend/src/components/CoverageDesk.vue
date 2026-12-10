<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Radio } from 'lucide-vue-next'
import { post,type Row } from '../api'
const report=ref<Row|null>(null)
const ready=ref(false)
let timer:ReturnType<typeof setInterval>, alive=true
async function load(){
 try{const r=await post('/observatory/compare',{window:{preset:'3'},theme:''});if(alive)report.value=r}
 catch{if(alive)ready.value=true}
}
onMounted(()=>{void load();timer=setInterval(load,60000)})
onUnmounted(()=>{alive=false;clearInterval(timer)})
const active=computed<Row[]>(()=>report.value?.panels||[])
</script>
<template>
 <section class="panel coverage-desk">
  <div class="panel-head"><h2><Radio :size="17"/>近三日采样覆盖</h2><span class="muted">{{report?.collector_enabled?'定时采集已开启':'定时采集已暂停'}}</span></div>
  <div v-if="active.length" class="coverage-cards">
    <article v-for="p in active" :key="p.id"><div><strong>{{p.label}}</strong><small>{{p.kind}}</small></div><span class="coverage-count">{{p.total}} 条</span><p><b :class="{present:p.total}">{{p.coverage}}</b><small>成功 {{p.success}} 次 · 异常 {{p.failed}} 次<span v-if="p.archived"> · 同期归档 {{p.archived}} 条</span></small></p></article>
  </div>
  <div v-else class="empty small">{{ready?'暂时无法读取采样记录':'正在读取采样记录…'}}</div>
 </section>
</template>
