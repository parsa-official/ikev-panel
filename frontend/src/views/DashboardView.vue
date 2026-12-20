<template>
  <div class="page">
    <div class="page-head">
      <h1>{{ t('nav.dashboard') }}</h1>
      <div class="spacer"></div>
      <a-button v-if="!isMobile" @click="router.push({ name: 'bulk' })"><UsergroupAddOutlined /> {{ t('nav.bulk') }}</a-button>
      <a-button v-if="!isMobile" type="primary" @click="ui.openCreate()"><PlusOutlined /> {{ t('users.new') }}</a-button>
    </div>

    <a-alert v-for="h in hints" :key="h.key" type="info" show-icon class="mb" :message="t('dash.method_off', { m: h.label })">
      <template #description><span>{{ t('dash.enable_with') }}</span> <code class="ltr">{{ h.command }}</code></template>
    </a-alert>
    <a-alert v-if="dash && dash.worker.health === 'error'" type="error" show-icon class="mb" :message="t('worker.error')" :description="dash.worker.last_error" />

    <!-- server status, refreshed every 3 s while the tab is visible -->
    <div class="card-grid" data-test="status-cards">
      <template v-if="stats">
        <a-card v-for="g in gauges" :key="g.key" size="small" class="stat">
          <div class="stat-label">{{ g.label }}</div>
          <div class="stat-value num">{{ pct(g.value) }}</div>
          <div class="bar" :class="stats.levels[g.key]"><span :style="{ width: g.value + '%' }"></span></div>
          <div class="muted small mt-xs">{{ g.sub }}</div>
        </a-card>
        <a-card size="small" class="stat">
          <div class="stat-label">{{ t('dash.network') }}</div>
          <div class="stat-value small-v num">↓ {{ speed(stats.system.rx_speed) }}</div>
          <div class="num muted">↑ {{ speed(stats.system.tx_speed) }}</div>
        </a-card>
        <a-card size="small" class="stat">
          <div class="stat-label">{{ t('dash.vpn') }}</div>
          <div class="stat-value small-v row"><span class="dot" :class="{ on: stats.strongswan_active }"></span>{{ stats.strongswan_active ? t('dash.running') : t('dash.stopped') }}</div>
          <div class="muted small">{{ t('dash.devices_online', { n: num(stats.vpn_online) }) }} · {{ t('dash.uptime', { x: duration(stats.system.uptime) }) }}</div>
        </a-card>
      </template>
      <template v-else><a-card v-for="i in 6" :key="i" size="small"><a-skeleton active :paragraph="{ rows: 1 }" /></a-card></template>
    </div>

    <div class="card-grid mt">
      <a-card v-for="c in countCards" :key="c.key" size="small" class="count" hoverable @click="router.push({ name: 'users', query: c.filter ? { f: c.filter } : {} })">
        <div class="stat-label">{{ c.label }}</div>
        <div class="stat-value num">{{ c.value }}</div>
      </a-card>
    </div>

    <div class="two-col mt">
      <a-card :title="t('dash.traffic_30')" size="small">
        <UsageChart v-if="dash" :data="dash.chart" />
        <a-skeleton v-else active />
      </a-card>
      <a-card :title="t('dash.top_month')" size="small">
        <template v-if="dash">
          <div v-if="!dash.top.length" class="empty">{{ t('dash.no_traffic') }}</div>
          <div v-for="u in dash.top" :key="u.id" class="top-row">
            <router-link :to="{ name: 'user', params: { id: u.id } }" class="ltr ellipsis top-name">{{ u.name }}</router-link>
            <div class="bar grow"><span :style="{ width: u.pct + '%' }"></span></div>
            <span class="num small nowrap">{{ size(u.bytes) }}</span>
          </div>
        </template>
        <a-skeleton v-else active />
      </a-card>
    </div>

    <div class="two-col mt">
      <a-card :title="t('dash.online_now')" size="small">
        <template v-if="dash">
          <div v-if="!dash.online_now.length" class="empty">{{ t('dash.nobody_online') }}</div>
          <div v-for="u in dash.online_now" :key="u.id" class="top-row">
            <span class="dot on"></span>
            <router-link :to="{ name: 'user', params: { id: u.id } }" class="ltr ellipsis grow">{{ u.username }}</router-link>
            <span class="muted small">{{ t('dash.n_devices', { n: num(u.online) }, u.online) }}</span>
          </div>
        </template>
        <a-skeleton v-else active />
      </a-card>
      <a-card :title="t('dash.unmanaged')" size="small" data-test="unmanaged">
        <template v-if="dash">
          <div v-if="!dash.unmanaged.length" class="empty">{{ t('dash.no_unmanaged') }}</div>
          <p v-else class="muted small">{{ t('dash.unmanaged_help') }}</p>
          <div v-for="r in dash.unmanaged" :key="r.id" class="top-row">
            <span class="ltr ellipsis grow">{{ r.name }}</span>
            <a-tag>{{ r.kind === 'cert' ? t('login.cert_short') : t('login.eap_short') }}</a-tag>
            <a-tooltip v-if="r.conflict" :title="t('dash.conflict')"><a-tag color="orange">{{ t('dash.name_taken') }}</a-tag></a-tooltip>
            <a-button v-else size="small" type="primary" ghost :loading="importing === r.id" @click="importLogin(r)">{{ r.merge ? t('dash.attach') : t('dash.import') }}</a-button>
          </div>
        </template>
        <a-skeleton v-else active />
      </a-card>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { PlusOutlined, UsergroupAddOutlined } from '@ant-design/icons-vue'
import UsageChart from '@/components/UsageChart.vue'
import { api } from '@/api'
import { useFeedback, useIsMobile, usePolling } from '@/composables'
import { useUi } from '@/stores/ui'
import { duration, num, pct, size, speed } from '@/utils/format'

const { t } = useI18n()
const router = useRouter()
const ui = useUi()
const isMobile = useIsMobile()
const { message, fail } = useFeedback()
const stats = ref(null)
const dash = ref(null)
const importing = ref(null)

const hints = computed(() => dash.value?.hints || [])
const gauges = computed(() => {
  const s = stats.value.system
  return [
    { key: 'cpu', label: t('dash.cpu'), value: s.cpu_percent, sub: t('dash.cores', { n: num(s.cpu_cores) }) + ' · ' + t('dash.load', { x: num(s.load1, 2) }) },
    { key: 'mem', label: t('dash.ram'), value: s.mem_percent, sub: `${size(s.mem_used)} / ${size(s.mem_total)}` },
    { key: 'swap', label: t('dash.swap'), value: s.swap_percent, sub: `${size(s.swap_used)} / ${size(s.swap_total)}` },
    { key: 'disk', label: t('dash.disk'), value: s.disk_percent, sub: `${size(s.disk_used)} / ${size(s.disk_total)}` },
  ]
})
const countCards = computed(() => {
  const c = (stats.value || dash.value)?.counts
  if (!c) return []
  return [
    { key: 'total', label: t('dash.total_users'), value: num(c.total), filter: '' },
    { key: 'active', label: t('status.active'), value: num(c.active), filter: 'active' },
    { key: 'online', label: t('dash.online'), value: `${num(c.online_users)} · ${t('dash.n_devices', { n: num(c.online_devices) }, c.online_devices)}`, filter: 'online' },
    { key: 'expired', label: t('status.expired'), value: num(c.expired), filter: 'expired' },
    { key: 'quota', label: t('status.quota'), value: num(c.quota), filter: 'quota' },
    { key: 'disabled', label: t('status.disabled'), value: num(c.disabled), filter: 'disabled' },
    { key: 'traffic', label: t('dash.total_traffic'), value: size(c.traffic), filter: '' },
  ]
})

async function loadStats() { stats.value = await api.get('stats/') }
async function loadDash() {
  try { dash.value = await api.get('dashboard/') } catch (e) { fail(e) }
}
usePolling(loadStats, 3000)
onMounted(() => { loadStats().catch(fail); loadDash() })
watch(() => ui.usersVersion, loadDash)

async function importLogin(r) {
  importing.value = r.id
  try {
    const res = await api.post(`unmanaged/${r.id}/import/`)
    message.success(res.message)
    await loadDash()
    ui.usersChanged()
  } catch (e) { fail(e) } finally { importing.value = null }
}
</script>

<style scoped>
.stat-label { color: var(--muted); font-size: 12.5px; }
.stat-value { font-size: 22px; font-weight: 700; margin: 2px 0 6px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.stat-value.small-v { font-size: 16px; margin-bottom: 4px; gap: 6px; }
.count { cursor: pointer; }
.count .stat-value { margin-bottom: 0; font-size: 20px; }
.mt-xs { margin-top: 6px; }
.top-row { display: flex; align-items: center; gap: 10px; padding: 7px 0; border-bottom: 1px solid var(--line); min-width: 0; }
.top-row:last-child { border-bottom: 0; }
.top-name { width: 120px; flex: none; }
code { font-size: 12px; background: var(--soft); padding: 2px 6px; border-radius: 5px; }
</style>
