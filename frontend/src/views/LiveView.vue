<template>
  <div class="page">
    <div class="page-head">
      <h1>{{ t('nav.live') }}</h1>
      <a-badge v-if="d" :status="d.stale ? 'warning' : 'processing'" :text="d.stale ? t('live.stale') : t('live.auto')" />
      <div class="spacer"></div>
    </div>
    <div class="card-grid mb">
      <a-card size="small">
        <div class="muted small">{{ t('live.pool') }}</div>
        <div class="big num">{{ d ? `${num(d.pool_used)} / ${num(d.pool_size)}` : '–' }}</div>
        <div class="bar"><span :style="{ width: poolPct + '%' }"></span></div>
      </a-card>
      <a-card size="small">
        <div class="muted small">{{ t('live.total_speed') }}</div>
        <div class="big num">{{ d ? speed(d.total_speed) : '–' }}</div>
      </a-card>
    </div>
    <a-alert v-if="d && !d.available" type="info" show-icon class="mb" :message="t('live.no_data')" />
    <a-table v-if="!isMobile" :data-source="d?.rows || []" :columns="columns" :row-key="(r) => r.ike_id + '-' + r.started" :loading="!d" size="middle" :pagination="false" table-layout="fixed">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'login'">
          <router-link v-if="record.user_id" :to="{ name: 'user', params: { id: record.user_id } }" class="ltr">{{ record.login }}</router-link>
          <span v-else class="ltr">{{ record.login }}</span>
          <a-tag class="ms">{{ record.method }}</a-tag>
        </template>
        <template v-else-if="column.key === 'ip'"><span class="ltr">{{ record.virtual_ip }}</span><div class="ltr small muted ellipsis">{{ record.remote_host }}</div></template>
        <template v-else-if="column.key === 'since'">{{ ago(record.started) }}</template>
        <template v-else-if="column.key === 'traffic'"><span class="num">{{ size(record.bytes) }}</span><div class="small muted num">{{ speed(record.speed) }}</div></template>
        <template v-else-if="column.key === 'actions'"><a-button size="small" danger @click="disconnect(record)">{{ t('live.disconnect') }}</a-button></template>
      </template>
      <template #emptyText><div class="empty">{{ t('live.none') }}</div></template>
    </a-table>
    <div v-else class="stack">
      <div v-if="d && !d.rows.length" class="empty">{{ t('live.none') }}</div>
      <a-card v-for="r in d?.rows || []" :key="r.ike_id + '-' + r.started" size="small">
        <div class="row"><span class="dot on"></span>
          <router-link v-if="r.user_id" :to="{ name: 'user', params: { id: r.user_id } }" class="ltr ellipsis grow">{{ r.login }}</router-link>
          <span v-else class="ltr ellipsis grow">{{ r.login }}</span>
          <a-tag>{{ r.method }}</a-tag></div>
        <div class="row small muted mt-s"><span class="ltr">{{ r.virtual_ip }}</span><span class="ltr ellipsis">{{ r.remote_host }}</span></div>
        <div class="row mt-s"><span class="num small">{{ size(r.bytes) }} · {{ speed(r.speed) }}</span><span class="small muted">{{ ago(r.started) }}</span>
          <div class="grow"></div><a-button size="small" danger @click="disconnect(r)">{{ t('live.disconnect') }}</a-button></div>
      </a-card>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '@/api'
import { useFeedback, useIsMobile, usePolling } from '@/composables'
import { ago, num, size, speed } from '@/utils/format'

const { t } = useI18n()
const isMobile = useIsMobile()
const { message, fail, confirm } = useFeedback()
const d = ref(null)
const poolPct = computed(() => (d.value && d.value.pool_size ? Math.min(100, Math.round((100 * d.value.pool_used) / d.value.pool_size)) : 0))
const columns = computed(() => [
  { key: 'login', title: t('live.login'), width: '28%' },
  { key: 'ip', title: t('live.address'), width: '26%' },
  { key: 'since', title: t('live.since'), width: '14%' },
  { key: 'traffic', title: t('live.traffic'), width: '16%' },
  { key: 'actions', title: '', width: 120, align: 'end' },
])
async function load() { d.value = await api.get('live/') }
usePolling(load, 5000)
onMounted(() => load().catch(fail))
async function disconnect(r) {
  const ok = await confirm({ title: t('live.disconnect_q', { name: r.login }), content: t('live.disconnect_text') })
  if (!ok) return
  try { message.success((await api.post('live/disconnect/', { ike_id: r.ike_id, started: r.started })).message) } catch (e) { fail(e) }
}
</script>
<style scoped>
.big { font-size: 20px; font-weight: 700; margin: 2px 0 6px; }
.ms { margin-inline-start: 6px; }
</style>
