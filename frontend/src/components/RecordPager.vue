<script setup lang="ts">
import { computed } from 'vue'
import { ChevronLeft, ChevronRight } from 'lucide-vue-next'
import { number } from '../api'

const props = defineProps<{page:number; total:number; size:number; unit:string; label:string; pending?:boolean}>()
const emit = defineEmits<{change:[page:number]}>()
const pages = computed(() => Math.ceil(props.total / props.size))
</script>

<template>
  <nav class="pager record-pager" :aria-label="label" :aria-busy="pending">
    <button class="button compact" type="button" :disabled="pending || page===0" @click="emit('change',page-1)">
      <ChevronLeft :size="15"/>上一页
    </button>
    <span aria-live="polite">
      <strong>{{pages ? page+1 : 0}} / {{number(pages)}} 页</strong> · 共 {{number(total)}} {{unit}}
    </span>
    <button class="button compact" type="button" :disabled="pending || page+1>=pages" @click="emit('change',page+1)">
      下一页<ChevronRight :size="15"/>
    </button>
  </nav>
</template>
