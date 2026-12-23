<template>
  <a-card size="small" :title="t('apk.title')" data-test="apk-manager">
    <p class="muted small">{{ t('apk.help') }}</p>
    <template v-if="info">
      <dl class="kv apk-kv">
        <dt>{{ t('apk.version') }}</dt>
        <dd>
          <a-input v-model:value="version" size="small" class="ltr ver" :maxlength="40" :placeholder="t('apk.version_hint')" data-test="apk-version" @press-enter="saveVersion" />
          <a-button size="small" :disabled="version === (info.version || '')" @click="saveVersion">{{ t('common.save') }}</a-button>
        </dd>
        <dt>SHA-256</dt>
        <dd class="sha"><code class="ltr" data-test="apk-sha">{{ info.sha256 }}</code>
          <a-button size="small" type="text" :aria-label="t('common.copy_x', { x: 'SHA-256' })" @click="copy(info.sha256, 'SHA-256')"><CopyOutlined /></a-button></dd>
        <dt>{{ t('apk.size') }}</dt><dd>{{ size(info.size) }}</dd>
        <dt>{{ t('apk.link') }}</dt><dd><a :href="url" class="ltr">{{ url }}</a></dd>
      </dl>
      <p class="muted small">{{ t('apk.compare') }}</p>
    </template>
    <div v-else class="empty">{{ t('apk.none') }}</div>
    <div class="row wrap mt-s">
      <a-input v-if="!info" v-model:value="version" size="middle" class="ltr ver" :maxlength="40" :placeholder="t('apk.version_hint')" />
      <a-button type="primary" :loading="progress !== null" data-test="apk-upload" @click="fileInput.click()"><UploadOutlined /> {{ info ? t('apk.replace') : t('apk.upload') }}</a-button>
      <a-button v-if="info" danger @click="remove"><DeleteOutlined /> {{ t('common.delete') }}</a-button>
      <input ref="fileInput" type="file" accept=".apk,application/vnd.android.package-archive" class="file-input" data-test="apk-file" @change="onFile" />
    </div>
    <a-progress v-if="progress !== null" :percent="Math.round(progress * 100)" size="small" class="mt-s" />
    <p class="muted small mt-s">{{ t('apk.limits', { n: num(maxMb) }) }} {{ t('apk.gpl') }} <a :href="source" target="_blank" rel="noopener" class="ltr">{{ source }}</a></p>
  </a-card>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { CopyOutlined, DeleteOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, uploadWithProgress } from '@/api'
import { useFeedback } from '@/composables'
import { num, size } from '@/utils/format'

const { t } = useI18n()
const { message, fail, confirm, copy } = useFeedback()
const info = ref(null)
const url = ref('/apk/strongswan.apk')
const source = ref('https://github.com/strongswan/strongswan')
const maxMb = ref(40)
const version = ref('')
const progress = ref(null)
const fileInput = ref(null)

function apply(d) {
  info.value = d.apk
  url.value = d.url
  source.value = d.source
  maxMb.value = d.max_mb
  version.value = d.apk?.version || ''
}
async function load() {
  try { apply(await api.get('apk/')) } catch (e) { fail(e) }
}
async function onFile(e) {
  const f = e.target.files?.[0]
  e.target.value = ''
  if (!f) return
  if (f.size > maxMb.value * 1024 * 1024) { message.error(t('apk.too_big', { n: num(maxMb.value) })); return }
  const form = new FormData()
  form.append('file', f)
  if (!info.value && version.value) form.append('version', version.value)
  progress.value = 0
  try {
    const d = await uploadWithProgress('apk/', form, (p) => { progress.value = p })
    apply(d)
    message.success(d.message)
  } catch (err) { fail(err) } finally { progress.value = null }
}
async function saveVersion() {
  try {
    const d = await api.patch('apk/', { version: version.value })
    apply(d)
    message.success(d.message)
  } catch (e) { fail(e) }
}
async function remove() {
  if (!(await confirm({ title: t('apk.delete_q'), okType: 'danger', okText: t('common.delete') }))) return
  try {
    const d = await api.del('apk/')
    apply(d)
    message.success(d.message)
  } catch (e) { fail(e) }
}
onMounted(load)
</script>

<style scoped>
.file-input { display: none; }
.apk-kv dd { display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: wrap; }
.ver { width: 160px; max-width: 100%; }
.sha code { font-size: 11px; overflow-wrap: anywhere; word-break: break-all; min-width: 0; flex: 1; }
.empty { padding: 10px 0; color: var(--muted); }
</style>
