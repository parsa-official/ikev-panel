<template>
  <a-tag :color="color" class="status-tag">{{ label }}</a-tag>
</template>
<script setup>
import { computed } from 'vue'
const props = defineProps({ status: { type: String, required: true }, label: { type: String, default: '' } })
const COLORS = { active: 'green', expired: 'orange', quota: 'volcano', disabled: 'default', deleting: 'red' }
const color = computed(() => COLORS[props.status] || 'default')
</script>
<style scoped>.status-tag { margin-inline-end: 0; }</style>
