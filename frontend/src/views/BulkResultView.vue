<template>
  <div class="page">
    <div class="page-head">
      <a-button type="text" :aria-label="t('common.back')" @click="router.push({ name: 'users' })"><ArrowLeftOutlined class="flip" /></a-button>
      <h1>{{ t('bulk.result') }}</h1>
      <span v-if="d" class="muted num">{{ num(d.count) }}</span>
      <div class="spacer"></div>
      <template v-if="d">
        <a-button data-test="copy-all" @click="copy(d.all_text, t('bulk.all'))"><CopyOutlined /> {{ t('bulk.copy_all') }}</a-button>
        <a-button :href="files + 'users.csv'"><DownloadOutlined /> CSV</a-button>
        <a-button v-if="d.has_certs" :href="d.ready_p12 ? files + 'android-files.zip' : undefined" :disabled="!d.ready_p12"><FileZipOutlined /> {{ t('bulk.zip') }}</a-button>
        <a-button @click="router.push({ name: 'batch-print', params: { batch } })"><PrinterOutlined /> {{ t('bulk.print') }}</a-button>
      </template>
    </div>
    <a-alert v-if="d && d.pending" type="info" show-icon class="mb" :message="t('bulk.pending', { n: num(d.pending) })" />
    <a-table :data-source="d?.rows || []" :columns="columns" row-key="id" :loading="!d" size="small" :pagination="false" table-layout="fixed">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'username'"><router-link :to="{ name: 'user', params: { id: record.id } }" class="ltr">{{ record.username }}</router-link></template>
        <template v-else-if="column.key === 'password'"><span class="ltr mono">{{ record.password || '–' }}</span></template>
        <template v-else-if="column.key === 'p12'"><span class="ltr mono">{{ record.has_cert ? (record.p12_password || '…') : '–' }}</span></template>
        <template v-else-if="column.key === 'state'"><a-tag v-if="record.pending" color="processing">{{ t('bulk.making') }}</a-tag><StatusTag v-else :status="record.status" :label="record.status_label" /></template>
        <template v-else-if="column.key === 'actions'"><a-button size="small" type="primary" ghost @click="ui.openDelivery(record.id)"><ShareIcon /> {{ t('users.share') }}</a-button></template>
      </template>
    </a-table>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { ArrowLeftOutlined, CopyOutlined, DownloadOutlined, FileZipOutlined, PrinterOutlined } from '@ant-design/icons-vue'
import ShareIcon from '@/components/ShareIcon.vue'
import StatusTag from '@/components/StatusTag.vue'
import { api } from '@/api'
import { useFeedback } from '@/composables'
import { useUi } from '@/stores/ui'
import { apiBase } from '@/panel'
import { num } from '@/utils/format'

const props = defineProps({ batch: { type: String, required: true } })
const { t } = useI18n()
const router = useRouter()
const ui = useUi()
const { fail, copy } = useFeedback()
const d = ref(null)
const files = computed(() => `${apiBase}files/batches/${props.batch}/`)
const columns = computed(() => [
  { key: 'username', title: t('create.username') },
  { key: 'password', title: t('create.password') },
  { key: 'p12', title: t('detail.p12_password') },
  { key: 'state', title: t('users.col_status'), width: 130 },
  { key: 'actions', title: '', width: 90, align: 'end' },
])
let timer = null
async function load() {
  try {
    d.value = await api.get(`batches/${props.batch}/`)
    clearTimeout(timer)
    if (d.value.pending) timer = setTimeout(load, 4000)
  } catch (e) {
    fail(e)
    if (e.status === 404) router.replace({ name: 'users' })
  }
}
onMounted(load)
onBeforeUnmount(() => clearTimeout(timer))
</script>
<style scoped>
:global(html[dir='rtl']) .flip { transform: scaleX(-1); }
.page-head a.ant-btn { display: inline-flex; align-items: center; gap: 6px; }
</style>
