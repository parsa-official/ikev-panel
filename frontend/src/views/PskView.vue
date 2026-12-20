<template>
  <div class="page narrow">
    <div class="page-head"><h1>{{ t('nav.psk') }}</h1></div>
    <a-skeleton v-if="!d" active />
    <template v-else>
      <a-alert v-if="!d.enabled" type="info" show-icon :message="t('psk.off')">
        <template #description>{{ t('dash.enable_with') }} <code class="ltr">{{ d.enable_cmd }}</code></template>
      </a-alert>
      <template v-else>
        <a-card size="small" :title="t('psk.settings')">
          <p class="muted small">{{ t('psk.help') }}</p>
          <CopyField :label="t('app.server')" :value="d.server" />
          <CopyField v-if="d.key" :label="t('psk.key')" :value="d.key" secret />
          <p v-else class="muted">{{ t('psk.no_key') }}</p>
          <p class="muted small mt-s">{{ t('psk.changed', { x: d.changed_at ? dateTime(d.changed_at) : '–' }) }}</p>
          <a-alert v-if="d.requested" type="info" show-icon class="mb" :message="t('psk.requested')" />
          <a-alert v-if="d.last_error" type="error" show-icon class="mb" :message="d.last_error" />
          <a-button danger :disabled="d.requested" data-test="psk-new" @click="newKey"><SyncOutlined /> {{ t('psk.new') }}</a-button>
        </a-card>
        <a-card size="small" :title="t('psk.devices')" class="mt">
          <div v-if="!d.rows.length" class="empty">{{ t('psk.no_devices') }}</div>
          <div v-for="r in d.rows" :key="r.ike_id + '-' + r.started" class="row sess">
            <span class="dot on"></span><span class="ltr">{{ r.virtual_ip }}</span><span class="ltr muted small ellipsis">{{ r.remote_host }}</span>
            <div class="grow"></div><span class="small muted">{{ ago(r.started) }}</span>
            <a-button size="small" danger @click="disconnect(r)">{{ t('live.disconnect') }}</a-button>
          </div>
        </a-card>
      </template>
    </template>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { SyncOutlined } from '@ant-design/icons-vue'
import CopyField from '@/components/CopyField.vue'
import { api } from '@/api'
import { useFeedback, usePolling } from '@/composables'
import { ago, dateTime } from '@/utils/format'

const { t } = useI18n()
const { message, fail, confirm } = useFeedback()
const d = ref(null)
async function load() { d.value = await api.get('psk/') }
usePolling(load, 10000)
onMounted(() => load().catch(fail))
async function newKey() {
  const ok = await confirm({ title: t('psk.new_q'), content: t('psk.new_warning'), okType: 'danger', okText: t('psk.new') })
  if (!ok) return
  try { message.success((await api.post('psk/')).message); await load() } catch (e) { fail(e) }
}
async function disconnect(r) {
  try { message.success((await api.post('live/disconnect/', { ike_id: r.ike_id, started: r.started })).message) } catch (e) { fail(e) }
}
</script>
<style scoped>
.narrow { max-width: 760px; }
.sess { padding: 6px 0; border-bottom: 1px solid var(--line); }
.sess:last-child { border-bottom: 0; }
code { font-size: 12px; background: var(--soft); padding: 2px 6px; border-radius: 5px; }
</style>
