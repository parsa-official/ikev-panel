<template>
  <div class="chart-wrap">
    <div ref="el" class="chart" :aria-label="t('chart.label')" role="img"></div>
    <div class="row small muted mt-s"><span>{{ t('chart.total_30', { x: size(data?.total || 0) }) }}</span></div>
  </div>
</template>
<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import uPlot from 'uplot'
import 'uplot/dist/uPlot.min.css'
import { dayLabel, size } from '@/utils/format'
import { useSession } from '@/stores/session'

const props = defineProps({ data: { type: Object, default: null } })
const { t, locale } = useI18n()
const session = useSession()
const el = ref(null)
let plot = null
let ro = null

function build() {
  if (!el.value || !props.data) return
  plot?.destroy()
  const days = props.data.days
  const xs = days.map((_d, i) => i)
  const ys = days.map((d) => d.bytes)
  const dark = session.theme === 'dark'
  const axis = { stroke: dark ? '#93a0b8' : '#667085', grid: { stroke: dark ? '#263249' : '#eef0f4', width: 1 }, ticks: { show: false },
    font: '11px ' + (session.isFa ? 'Vazirmatn' : 'Inter') }
  const width = el.value.clientWidth || 300
  plot = new uPlot({
    width, height: 190, padding: [8, 8, 0, 0],
    legend: { show: false }, cursor: { y: false, points: { show: false } }, select: { show: false },
    scales: { x: { time: false, range: [-0.6, days.length - 0.4] }, y: { range: (_u, _min, max) => [0, max > 0 ? max * 1.1 : 1024 * 1024 * 1024] } },
    axes: [
      { ...axis, splits: () => xs.filter((i) => i % 5 === 4 || i === xs.length - 1), values: (_u, s) => s.map((i) => dayLabel(days[i].date)) },
      { ...axis, size: 64, values: (_u, s) => s.map((v) => size(v)) },
    ],
    series: [{}, { label: t('chart.traffic'), fill: '#0f766e', stroke: '#0f766e', paths: uPlot.paths.bars({ size: [0.7, 24] }), points: { show: false } }],
    hooks: {
      setCursor: [(u) => {
        const i = u.cursor.idx
        el.value?.setAttribute('title', i === null || i === undefined ? '' : `${dayLabel(days[i].date)}: ${size(days[i].bytes)}`)
      }],
    },
  }, [xs, ys], el.value)
}

onMounted(() => {
  nextTick(build)
  ro = new ResizeObserver(() => { if (plot && el.value) plot.setSize({ width: el.value.clientWidth, height: 190 }) })
  ro.observe(el.value)
})
onBeforeUnmount(() => { ro?.disconnect(); plot?.destroy() })
watch(() => [props.data, session.theme, locale.value], () => nextTick(build))
</script>
<style scoped>
.chart { width: 100%; min-height: 190px; direction: ltr; }
.chart-wrap { min-width: 0; }
</style>
