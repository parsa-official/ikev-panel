<template>
  <div class="expiry">
    <div class="small">
      <template v-if="user.waiting_first_use"><span class="muted">{{ t('users.first_use_n', { n: num(user.first_use_days) }) }}</span></template>
      <template v-else-if="user.expires_at">
        <span v-if="user.days_left > 0" class="num">{{ t('users.days_left', { n: num(user.days_left) }, user.days_left) }}</span>
        <span v-else class="bad">{{ t('status.expired') }}</span>
        <span class="muted date"> · {{ date(user.expires_at) }}</span>
      </template>
      <span v-else class="muted">{{ t('users.no_expiry') }}</span>
    </div>
    <div v-if="user.time_percent !== null && !user.waiting_first_use" class="bar mt-xs" :class="level"><span :style="{ width: user.time_percent + '%' }"></span></div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { date, num } from '@/utils/format'
const props = defineProps({ user: { type: Object, required: true } })
const { t } = useI18n()
const level = computed(() => (props.user.days_left !== null && props.user.days_left <= 3 ? 'bad' : props.user.time_percent >= 80 ? 'warn' : ''))
</script>
<style scoped>.mt-xs { margin-top: 5px; } .bad { color: var(--bad); } .expiry { min-width: 0; } .small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }</style>
