<script setup lang="ts">
import { options,type TimeWindow } from '../management'
const props=defineProps<{modelValue:TimeWindow;label:string;allowAll?:boolean}>()
const emit=defineEmits<{'update:modelValue':[w:TimeWindow]}>()
function change(key:keyof TimeWindow,value:string|null){emit('update:modelValue',{...props.modelValue,[key]:value})}
</script><template>
<div class="time-inputs"><label><span>{{label}}</span><select :value="modelValue.preset" @change="change('preset',($event.target as HTMLSelectElement).value)"><option v-for="op in options.filter(o=>allowAll||o[0]!=='all')" :key="op[0]" :value="op[0]">{{op[1]}}</option></select></label>
<template v-if="modelValue.preset==='custom'"><label><span>开始 · 北京时间</span><input type="datetime-local" step="60" :value="modelValue.start" @input="change('start',($event.target as HTMLInputElement).value)"></label><label><span>结束 · 留空到现在</span><input type="datetime-local" step="60" :min="modelValue.start||undefined" :value="modelValue.end" @input="change('end',($event.target as HTMLInputElement).value||null)"></label></template></div>
</template>
