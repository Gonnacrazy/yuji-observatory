<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { CalendarRange, ChevronDown } from 'lucide-vue-next'
import { api } from '../api'
import TimePicker from './TimePicker.vue'
import { options, validWindow, type TimeWindow } from '../management'

const emit = defineEmits<{changed:[];message:[text:string]}>()
const applied = ref<TimeWindow>({preset:'all'})
const draft = ref<TimeWindow>({preset:'all'})
const expanded = ref(false)
const ready = ref(false)
const saving = ref(false)
const summary = computed(() => {
  if (!ready.value) return '读取中'
  const value = applied.value
  if (value.preset === 'custom') return (value.start || '').replace('T',' ')+' 至 '+(value.end?.replace('T',' ') || '现在')
  return options.find(([key]) => key === value.preset)?.[1] || '全部时间'
})
onMounted(async () => {
  try {
    applied.value = await api('/manage/display')
    draft.value = {...applied.value}
    ready.value = true
  } catch(e:any) { emit('message',e.message) }
})
function toggle() {
  draft.value = {...applied.value}
  expanded.value = !expanded.value
}
async function save() {
  saving.value = true
  try {
    await api('/manage/display',{method:'PUT',body:JSON.stringify(draft.value)})
    applied.value = {...draft.value}
    expanded.value = false
    emit('changed')
    emit('message','已更新工作台事件展示范围')
  } catch(e:any) { emit('message',e.message) }
  finally { saving.value = false }
}
</script>
<template>
  <section class="range-control">
    <button class="range-toggle" :aria-expanded="expanded" :disabled="!ready || saving" @click="toggle">
      <CalendarRange :size="17"/><span>事件展示范围</span><strong>{{summary}}</strong><ChevronDown :size="16"/>
    </button>
    <form v-if="expanded" class="range-edit" @submit.prevent="save">
      <TimePicker v-model="draft" label="展示时间" allow-all/>
      <small>按首次发现时间筛选 · 北京时间 · 工作台共用</small>
      <button class="button primary compact" :disabled="saving || !validWindow(draft)">应用范围</button>
    </form>
  </section>
</template>
