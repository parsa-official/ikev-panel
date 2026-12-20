<template>
  <div class="usage">
    <div class="row small"><span class="num">{{ size(user.used_bytes) }}</span><span class="muted">/</span>
      <span class="muted num">{{ user.traffic_limit === null ? t('users.unlimited') : size(user.traffic_limit) }}</span></div>
    <div v-if="user.usage_percent !== null" class="bar mt-xs" :class="level"><span :style="{ width: user.usage_percent + '%' }"></span></div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { size } from '@/utils/format'
const props = defineProps({ user: { type: Object, required: true } })
const { t } = useI18n()
const level = computed(() => (props.user.usage_percent >= 90 ? 'bad' : props.user.usage_percent >= 70 ? 'warn' : ''))
</script>
<style scoped>.usage { min-width: 0; } .mt-xs { margin-top: 5px; } .row { gap: 4px; }</style>
