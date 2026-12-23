<template>
  <a-card size="small" :title="t('apk.title')" data-test="apk-manager">
    <p class="muted small">{{ t('apk.help') }}</p>
    <div v-for="a in apps" :key="a.app" class="app" :data-test="`apk-${a.app}`">
      <div class="app-head">
        <picture class="app-ico"><source type="image/webp" :srcset="`/static/vpn/apps/${a.app}-96.webp`"><img :src="`/static/vpn/apps/${a.app}-96.png`" alt="" width="36" height="36"></picture>
        <b class="grow">{{ a.app === 'strongswan' ? 'strongSwan' : t('apk.ikev2') }}</b>
        <code class="ltr muted small pkg">{{ a.packages.join(' / ') }}</code>
      </div>
      <template v-if="a.file">
        <dl class="kv apk-kv">
          <dt>{{ t('apk.version') }}</dt>
          <dd>
            <a-input v-model:value="versions[a.app]" size="small" class="ltr ver" :maxlength="40" :data-test="`apk-version-${a.app}`" @press-enter="saveVersion(a)" />
            <a-button size="small" :disabled="versions[a.app] === (a.file.version || '')" @click="saveVersion(a)">{{ t('common.save') }}</a-button>
          </dd>
          <dt>{{ t('apk.package') }}</dt><dd><code class="ltr">{{ a.file.package }}</code></dd>
          <dt>SHA-256</dt>
          <dd class="sha"><code class="ltr" :data-test="`apk-sha-${a.app}`">{{ a.file.sha256 }}</code>
            <a-button size="small" type="text" :aria-label="t('common.copy_x', { x: 'SHA-256' })" @click="copy(a.file.sha256, 'SHA-256')"><CopyOutlined /></a-button></dd>
          <dt>{{ t('apk.size') }}</dt><dd>{{ size(a.file.size) }}</dd>
          <dt>{{ t('apk.link') }}</dt><dd><a :href="a.url" class="ltr">{{ a.url }}</a></dd>
        </dl>
      </template>
      <div v-else class="empty">{{ t('apk.none') }}</div>
      <div class="row wrap mt-s">
        <a-button type="primary" :loading="progress[a.app] !== undefined" :data-test="`apk-upload-${a.app}`" @click="pick(a.app)"><UploadOutlined /> {{ a.file ? t('apk.replace') : t('apk.upload') }}</a-button>
        <a-button v-if="a.file" danger @click="remove(a)"><DeleteOutlined /> {{ t('common.delete') }}</a-button>
      </div>
      <a-progress v-if="progress[a.app] !== undefined" :percent="Math.round(progress[a.app] * 100)" size="small" class="mt-s" />
      <p v-if="a.source" class="muted small mt-s">{{ t('apk.gpl') }} <a :href="a.source" target="_blank" rel="noopener" class="ltr">{{ a.source }}</a></p>
    </div>
    <input ref="fileInput" type="file" accept=".apk,application/vnd.android.package-archive" class="file-input" data-test="apk-file" @change="onFile" />
    <p class="muted small mt-s">{{ t('apk.limits', { n: num(maxMb) }) }} {{ t('apk.compare') }}</p>
  </a-card>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { CopyOutlined, DeleteOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, uploadWithProgress } from '@/api'
import { useFeedback } from '@/composables'
import { num, size } from '@/utils/format'

const { t } = useI18n()
const { message, fail, confirm, copy } = useFeedback()
const apps = ref([])
const maxMb = ref(120)
const versions = reactive({})
const progress = reactive({})
const fileInput = ref(null)
let target = ''

function apply(d) {
  apps.value = d.apps
  maxMb.value = d.max_mb
  for (const a of d.apps) versions[a.app] = a.file?.version || ''
}
async function load() {
  try { apply(await api.get('apk/')) } catch (e) { fail(e) }
}
function pick(app) {
  target = app
  fileInput.value.click()
}
async function onFile(e) {
  const f = e.target.files?.[0]
  e.target.value = ''
  if (!f || !target) return
  if (f.size > maxMb.value * 1024 * 1024) { message.error(t('apk.too_big', { n: num(maxMb.value) })); return }
  const app = target
  const form = new FormData()
  form.append('file', f)
  progress[app] = 0
  try {
    const d = await uploadWithProgress(`apk/${app}/`, form, (p) => { progress[app] = p })
    apply(d)
    message.success(d.message)
  } catch (err) { fail(err) } finally { delete progress[app] }
}
async function saveVersion(a) {
  try {
    const d = await api.patch(`apk/${a.app}/`, { version: versions[a.app] })
    apply(d)
    message.success(d.message)
  } catch (e) { fail(e) }
}
async function remove(a) {
  if (!(await confirm({ title: t('apk.delete_q'), okType: 'danger', okText: t('common.delete') }))) return
  try {
    const d = await api.del(`apk/${a.app}/`)
    apply(d)
    message.success(d.message)
  } catch (e) { fail(e) }
}
onMounted(load)
</script>

<style scoped>
.file-input { display: none; }
.app { border: 1px solid var(--line); border-radius: 10px; padding: 10px; margin-top: 10px; }
.app-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.app-head .grow { flex: 1; min-width: 0; }
.app-ico { display: block; width: 36px; height: 36px; border-radius: 22%; overflow: hidden; box-shadow: 0 0 0 1px var(--line); flex: none; }
.app-ico img { display: block; width: 100%; height: 100%; }
.pkg { overflow-wrap: anywhere; }
.apk-kv dd { display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: wrap; }
.ver { width: 160px; max-width: 100%; }
.sha code { font-size: 11px; overflow-wrap: anywhere; word-break: break-all; min-width: 0; flex: 1; }
.empty { padding: 6px 0; color: var(--muted); }
</style>
