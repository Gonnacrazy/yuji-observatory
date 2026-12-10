<script setup lang="ts">
import { onMounted, onBeforeUnmount, watch, ref } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart, PieChart, GraphChart, BarChart } from 'echarts/charts'
import { TooltipComponent, GridComponent, LegendComponent } from 'echarts/components'
import { LabelLayout } from 'echarts/features'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([LineChart, PieChart, GraphChart, BarChart, TooltipComponent, GridComponent, LegendComponent, LabelLayout, CanvasRenderer])
const props = defineProps<{ option: any; selectedGraphIndex?: number }>()
const emit = defineEmits<{ select: [value: any] }>()
const el = ref<HTMLElement>()
let chart: echarts.ECharts | undefined
let observer: ResizeObserver | undefined
let frame = 0
let signature = ''
let selectedGraphIndex: number | undefined

function sync() {
  frame = 0
  const host = el.value
  if (!host) return
  const width = host.clientWidth, height = host.clientHeight
  // Graph transforms require a non-zero viewport during tab changes and resizing.
  if (width < 2 || height < 2) return
  if (!chart) {
    chart = echarts.init(host, undefined, {renderer:'canvas',width,height})
    chart.on('click', (p:any) => emit('select',p.data))
  } else if (chart.getWidth()!==width || chart.getHeight()!==height) {
    chart.resize({width,height})
  }
  const next = JSON.stringify(props.option)
  if (signature!==next) {
    chart.setOption(props.option,true)
    signature=next
    selectedGraphIndex=undefined
  }
  if (selectedGraphIndex!==props.selectedGraphIndex) {
    if (selectedGraphIndex!==undefined) chart.dispatchAction({type:'unselect',seriesIndex:0,dataType:'node',dataIndex:selectedGraphIndex})
    selectedGraphIndex=props.selectedGraphIndex
    if (selectedGraphIndex!==undefined) chart.dispatchAction({type:'select',seriesIndex:0,dataType:'node',dataIndex:selectedGraphIndex})
  }
}

function schedule() {
  if (!frame) frame=requestAnimationFrame(sync)
}

onMounted(() => {
  observer = new ResizeObserver(schedule)
  if (el.value) observer.observe(el.value)
  schedule()
})
watch(()=>props.option,schedule,{deep:true,flush:'post'})
watch(()=>props.selectedGraphIndex,schedule,{flush:'post'})
onBeforeUnmount(()=>{
  observer?.disconnect()
  if (frame) cancelAnimationFrame(frame)
  chart?.dispose()
  chart=undefined
})
</script>
<template><div ref="el" class="chart" /></template>
