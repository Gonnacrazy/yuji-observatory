<script setup lang="ts">
import { computed } from 'vue'
import { Activity, Check, CircleAlert, Clock3 } from 'lucide-vue-next'

const props = defineProps<{status:string; title:string; detail?:string; value?:number; total?:number; showTrack?:boolean}>()
const running = computed(() => props.status==='running')
const measured = computed(() => props.value != null && props.total != null && props.total > 0)
const pending = computed(() => ['queued','waiting'].includes(props.status))
const labels:Record<string,string> = {
  queued:'等待执行', waiting:'等待验证', running:'执行中', completed:'已完成',
  failed:'执行失败', partial:'部分完成', interrupted:'已中断', cancelled:'已取消', empty:'无新增',
  pausing:'正在暂停', paused:'已暂停', pending:'待处理', processing:'处理中', stopping:'正在停止',
}
</script>

<template>
  <div class="task-progress" :data-task-state="status">
    <div role="status" class="task-progress-copy">
      <Activity v-if="running" :size="17"/>
      <Clock3 v-else-if="pending" :size="17"/>
      <Check v-else-if="status==='completed' || status==='empty'" :size="17"/>
      <CircleAlert v-else :size="17"/>
      <strong>{{title}}</strong>
      <span>{{labels[status] || status}}</span>
    </div>
    <p v-if="detail">{{detail}}</p>
    <slot/>
    <progress v-if="running && measured" class="task-measured" :aria-label="title" :value="value" :max="total" />
    <div v-else-if="running && showTrack!==false" class="task-progress-track" role="progressbar" :aria-label="title"><i/></div>
  </div>
</template>

<style scoped>
.task-measured { display:block; width:100%; height:7px; margin-top:10px; accent-color:var(--accent,#318875); }
</style>
