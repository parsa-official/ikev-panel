<template>
  <div class="page">
    <div class="page-head">
      <h1>{{ t('nav.users') }}</h1>
      <span v-if="data" class="muted num">{{ num(data.count) }}</span>
      <div class="spacer"></div>
      <a-button v-if="!isMobile" @click="router.push({ name: 'bulk' })"><UsergroupAddOutlined /> {{ t('nav.bulk') }}</a-button>
      <a-button v-if="!isMobile" type="primary" data-test="new-user" @click="ui.openCreate()"><PlusOutlined /> {{ t('users.new') }}</a-button>
    </div>

    <div class="filters">
      <div class="chips-scroll" role="tablist">
        <button v-for="f in filters" :key="f.key" type="button" role="tab" :aria-selected="query.f === f.key" class="fchip" :class="{ on: query.f === f.key }"
          :data-test="'filter-' + f.key" @click="setFilter(f.key)">
          {{ f.label }}<span v-if="data && data.filter_counts[f.key] !== undefined" class="fcount num">{{ num(data.filter_counts[f.key]) }}</span>
        </button>
      </div>
      <div class="row tools">
        <a-input-search v-model:value="search" :placeholder="t('users.search')" allow-clear class="grow search" @search="applySearch" @change="debouncedSearch" />
        <a-select v-model:value="query.ordering" :options="sortOptions" class="sort" :aria-label="t('users.sort')" @change="load(1)" />
      </div>
    </div>

    <div v-if="selected.length" class="bulkbar" data-test="bulkbar">
      <span class="num">{{ t('users.selected', { n: num(selected.length) }) }}</span>
      <div class="grow"></div>
      <a-button size="small" @click="actions.askAmount('extend', [...selected])"><CalendarOutlined /> {{ t('actions.extend') }}</a-button>
      <a-button size="small" @click="actions.askAmount('traffic', [...selected])"><CloudUploadOutlined /> {{ t('actions.add_traffic') }}</a-button>
      <a-button size="small" @click="actions.bulk([...selected], 'enable')">{{ t('actions.enable') }}</a-button>
      <a-button size="small" @click="actions.bulk([...selected], 'disable')">{{ t('actions.disable') }}</a-button>
      <a-button size="small" @click="actions.shortenMany([...selected])"><ScissorOutlined /> {{ t('actions.shorten_many') }}</a-button>
      <a-button v-if="certOn" size="small" data-test="bulk-add-cert" @click="actions.addCertMany([...selected])"><PlatformIcon name="android" /> {{ t('actions.add_cert') }}</a-button>
      <a-button size="small" danger @click="actions.removeMany([...selected])"><DeleteOutlined /> {{ t('common.delete') }}</a-button>
      <a-button size="small" type="text" :aria-label="t('users.clear_selection')" @click="selected = []"><CloseOutlined /></a-button>
    </div>

    <!-- desktop: a table without horizontal scrolling -->
    <a-table v-if="!isMobile" :data-source="data?.results || []" :columns="columns" row-key="id" :loading="loading && !!data"
      :pagination="pagination" :row-selection="rowSelection" table-layout="fixed" size="middle" class="users-table" @change="onTableChange">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'user'">
          <div class="row">
            <router-link :to="{ name: 'user', params: { id: record.id } }" class="ltr ellipsis uname" :class="nameClass(record)"
              :title="nameTip(record)" :aria-label="nameTip(record)" :data-test="'name-' + record.username">{{ record.username }}</router-link>
            <LoginIcons :user="record" />
          </div>
          <div v-if="record.note" class="muted small ellipsis" :title="record.note">{{ record.note }}</div>
        </template>
        <template v-else-if="column.key === 'status'">
          <div class="row online" :data-test="'online-' + record.username">
            <span class="dot" :class="dotClass(record)" role="img" :title="dotTip(record)" :aria-label="dotTip(record)"></span>
            <span class="devs nowrap" dir="ltr">{{ devices(record) }}</span>
          </div>
        </template>
        <template v-else-if="column.key === 'usage'"><UsageBar :user="record" /></template>
        <template v-else-if="column.key === 'expiry'"><ExpiryBar :user="record" /></template>
        <template v-else-if="column.key === 'actions'">
          <div class="row actions">
            <a-button size="small" type="primary" ghost :data-test="'share-' + record.username" @click="ui.openDelivery(record.id)"><ShareIcon /> {{ t('users.share') }}</a-button>
            <UserMenu :user="record" :actions="actions" />
          </div>
        </template>
      </template>
      <template #emptyText><div class="empty">{{ query.q || query.f !== 'all' ? t('users.none_match') : t('users.none_yet') }}</div></template>
    </a-table>

    <!-- phones: cards -->
    <template v-else>
      <div v-if="!data" class="stack"><a-card v-for="i in 4" :key="i" size="small"><a-skeleton active :paragraph="{ rows: 2 }" /></a-card></div>
      <div v-else-if="!data.results.length" class="empty">{{ query.q || query.f !== 'all' ? t('users.none_match') : t('users.none_yet') }}</div>
      <div v-else class="stack">
        <a-card v-for="u in data.results" :key="u.id" size="small" class="ucard" :class="{ sel: selected.includes(u.id) }" :data-test="'ucard-' + u.username">
          <div class="row">
            <a-checkbox :checked="selected.includes(u.id)" :aria-label="t('users.select_x', { name: u.username })" @change="toggleSel(u.id)" />
            <router-link :to="{ name: 'user', params: { id: u.id } }" class="ltr ellipsis uname grow" :class="nameClass(u)"
              :title="nameTip(u)" :aria-label="nameTip(u)" :data-test="'name-' + u.username">{{ u.username }}</router-link>
            <LoginIcons :user="u" />
            <span class="row online" :data-test="'online-' + u.username">
              <span class="dot" :class="dotClass(u)" role="img" :title="dotTip(u)" :aria-label="dotTip(u)"></span>
              <span class="devs nowrap" dir="ltr">{{ devices(u) }}</span>
            </span>
          </div>
          <div v-if="u.note" class="muted small ellipsis mt-xs">{{ u.note }}</div>
          <div class="ugrid">
            <UsageBar :user="u" />
            <ExpiryBar :user="u" />
          </div>
          <div class="row mt-s">
            <div class="grow"></div>
            <a-button size="small" type="primary" ghost @click="ui.openDelivery(u.id)"><ShareIcon /> {{ t('users.share') }}</a-button>
            <UserMenu :user="u" :actions="actions" />
          </div>
        </a-card>
        <a-pagination v-if="data.count > query.page_size" class="mt" :current="query.page" :page-size="query.page_size" :total="data.count"
          size="small" :show-size-changer="false" @change="load" />
      </div>
    </template>

    <AmountModal v-model:open="actions.amount.value.open" v-bind="amountProps" @submit="actions.onAmount" />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { CalendarOutlined, CloseOutlined, CloudUploadOutlined, DeleteOutlined, PlusOutlined, ScissorOutlined, UsergroupAddOutlined } from '@ant-design/icons-vue'
import AmountModal from '@/components/AmountModal.vue'
import ExpiryBar from '@/components/ExpiryBar.vue'
import LoginIcons from '@/components/LoginIcons.vue'
import PlatformIcon from '@/components/PlatformIcon.vue'
import ShareIcon from '@/components/ShareIcon.vue'
import UsageBar from '@/components/UsageBar.vue'
import UserMenu from '@/components/UserMenu.vue'
import { api } from '@/api'
import { useFeedback, useIsMobile } from '@/composables'
import { useSession } from '@/stores/session'
import { useUi } from '@/stores/ui'
import { useUserActions } from '@/userActions'
import { num } from '@/utils/format'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const session = useSession()
const ui = useUi()
const isMobile = useIsMobile()
const { fail } = useFeedback()

const query = reactive({
  f: typeof route.query.f === 'string' ? route.query.f : 'all',
  q: typeof route.query.q === 'string' ? route.query.q : '',
  ordering: typeof route.query.o === 'string' ? route.query.o : '-created',
  page: Number(route.query.page) || 1,
  page_size: 25,
})
const search = ref(query.q)
const data = ref(null)
const loading = ref(false)
const selected = ref([])
const actions = useUserActions(() => load(query.page))

const certOn = computed(() => (session.meta?.create_methods || []).includes('cert'))
const filters = computed(() => session.meta?.filters || [{ key: 'all', label: t('users.all') }])
const sortOptions = computed(() => [
  { value: '-created', label: t('sort.newest') }, { value: 'created', label: t('sort.oldest') },
  { value: 'username', label: t('sort.name') }, { value: '-used', label: t('sort.most_used') },
  { value: 'expires', label: t('sort.expires_soon') }, { value: '-online', label: t('sort.online') },
])
const columns = computed(() => [
  { key: 'user', title: t('users.col_user'), width: '27%', sorter: true, sortOrder: sortOrderFor('username') },
  { key: 'status', title: t('users.col_online'), width: '12%', sorter: true, sortOrder: sortOrderFor('online') },
  { key: 'usage', title: t('users.col_usage'), width: '18%', sorter: true, sortOrder: sortOrderFor('used') },
  { key: 'expiry', title: t('users.col_expiry'), width: '20%', sorter: true, sortOrder: sortOrderFor('expires') },
  { key: 'actions', title: t('users.col_actions'), width: 130, align: 'end' },
])
function sortOrderFor(field) {
  if (query.ordering === field) return 'ascend'
  if (query.ordering === '-' + field) return 'descend'
  return null
}
const SORT_KEYS = { user: 'username', status: 'online', usage: 'used', expiry: 'expires' }
const pagination = computed(() => ({
  current: query.page, pageSize: query.page_size, total: data.value?.count || 0, showSizeChanger: true,
  pageSizeOptions: ['25', '50', '100', '200'], size: 'small', hideOnSinglePage: false,
  showTotal: (total) => t('users.total', { n: num(total) }, total),
}))
const rowSelection = computed(() => ({
  selectedRowKeys: selected.value,
  onChange: (keys) => { selected.value = keys },
  columnWidth: 44,
}))
const amountProps = computed(() => (actions.amount.value.kind === 'extend'
  ? { title: t('actions.extend'), unit: t('units.days'), presets: session.settings.days_presets || [30], initial: 30, min: 1, max: 3650, step: 1 }
  : { title: t('actions.add_traffic'), unit: 'GB', presets: session.settings.gb_presets || [10], initial: 10, min: 0.1, max: 100000, step: 0.5 }))

// the Online column: green = active and online, gray = active and offline, red = not active (whatever its devices do).
// Never colour only: the dot and the name carry the reason as a tooltip and aria-label.
const isActive = (u) => u.status === 'active'
const dotClass = (u) => (isActive(u) ? { on: u.online > 0 } : { bad: true })
const dotTip = (u) => [isActive(u) ? null : u.status_label, u.online > 0 ? t('users.online') : t('users.offline')].filter(Boolean).join(' · ')
const nameClass = (u) => (isActive(u) ? 'is-active' : 'is-inactive')
const nameTip = (u) => (isActive(u) ? u.username : `${u.username} · ${u.status_label}`)
function devices(u) {
  // online/max: 0/1, 1/2, 1/∞ (no limit)
  return `${num(u.online)}/${u.max_devices ? num(u.max_devices) : '∞'}`
}

async function load(page = 1) {
  query.page = page
  loading.value = true
  router.replace({ query: { ...(query.f !== 'all' ? { f: query.f } : {}), ...(query.q ? { q: query.q } : {}),
    ...(query.ordering !== '-created' ? { o: query.ordering } : {}), ...(page > 1 ? { page } : {}) } })
  try {
    data.value = await api.get('users/', { f: query.f, q: query.q, ordering: query.ordering, page, page_size: query.page_size })
    const visible = new Set(data.value.results.map((u) => u.id))
    selected.value = selected.value.filter((id) => visible.has(id))
  } catch (e) {
    fail(e)
  } finally {
    loading.value = false
  }
}
function setFilter(f) { query.f = f; selected.value = []; load(1) }
function applySearch() { query.q = search.value || ''; load(1) }
let searchTimer = null
function debouncedSearch() { clearTimeout(searchTimer); searchTimer = setTimeout(applySearch, 350) }
function onTableChange(pag, _filters, sorter) {
  if (pag.pageSize !== query.page_size) { query.page_size = pag.pageSize; return load(1) }
  const field = SORT_KEYS[sorter?.columnKey]
  const ordering = field && sorter.order ? (sorter.order === 'descend' ? '-' : '') + field : '-created'
  if (ordering !== query.ordering) { query.ordering = ordering; return load(1) }
  load(pag.current)
}
function toggleSel(id) {
  selected.value = selected.value.includes(id) ? selected.value.filter((x) => x !== id) : [...selected.value, id]
}

onMounted(() => load(query.page))
watch(() => ui.usersVersion, () => load(query.page))
watch(() => route.query.f, (f) => { if (typeof f === 'string' && f !== query.f) setFilter(f) })
</script>

<style scoped>
.filters { margin-bottom: 12px; }
.chips-scroll { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 6px; scrollbar-width: thin; }
.fchip { flex: none; display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--line); background: var(--card); color: var(--ink);
  border-radius: 999px; padding: 4px 12px; cursor: pointer; font: inherit; font-size: 13px; }
.fchip.on { border-color: var(--brand); color: var(--brand); background: color-mix(in srgb, var(--brand) 9%, var(--card)); font-weight: 600; }
.fcount { font-size: 11.5px; color: var(--muted); background: var(--soft); border-radius: 999px; padding: 0 7px; }
.tools { margin-top: 8px; gap: 8px; }
.search { max-width: 420px; }
.sort { width: 190px; flex: none; }
.bulkbar { position: sticky; top: calc(var(--topbar) + 6px); z-index: 20; display: flex; align-items: center; flex-wrap: wrap; gap: 6px;
  padding: 8px 12px; margin-bottom: 10px; background: var(--card); border: 1px solid var(--brand); border-radius: 10px; box-shadow: 0 6px 18px rgba(0,0,0,.08); }
.uname { font-weight: 600; max-width: 100%; }
.uname.is-active { color: var(--name-ok); }
.uname.is-inactive { color: var(--name-bad); }
.online { gap: 8px; flex-wrap: nowrap; }
.devs { font-variant-numeric: tabular-nums; font-weight: 600; font-size: 13px; }
.dot.bad { background: var(--name-bad); box-shadow: 0 0 0 3px color-mix(in srgb, var(--name-bad) 22%, transparent); }
.users-table :deep(.ant-table-cell) { overflow: hidden; }
.actions { justify-content: flex-end; flex-wrap: nowrap; }
.ucard.sel { outline: 2px solid var(--brand); }
.ugrid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 10px; }
.mt-xs { margin-top: 4px; }
@media (max-width: 767px) {
  .bulkbar { top: auto; bottom: calc(var(--bottombar) + 8px); position: fixed; inset-inline: 8px; z-index: 62; }
  .search { max-width: none; }
  .sort { width: 140px; }
}
</style>
