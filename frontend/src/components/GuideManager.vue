<template>
  <a-card size="small" :title="t('guide.title')" class="guide-card" data-test="guide-manager">
    <p class="muted small">{{ t('guide.help') }} <a :href="guideUrl" target="_blank" rel="noopener" class="ltr">{{ guideUrl }}</a></p>
    <a-radio-group v-model:value="device" button-style="solid" class="gdev" data-test="guide-device">
      <a-radio-button v-for="o in deviceOptions" :key="o.value" :value="o.value">{{ o.label }}</a-radio-button>
    </a-radio-group>
    <div class="row wrap mt-s">
      <a-button type="primary" :loading="uploading > 0" @click="fileInput.click()"><UploadOutlined /> {{ t('guide.add') }}</a-button>
      <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple class="file-input" data-test="guide-file" @change="onFiles" />
      <span class="muted small">{{ t('guide.limits', { n: num(maxMb) }) }}</span>
    </div>
    <a-progress v-if="uploading" :percent="Math.round((100 * uploaded) / uploading)" size="small" class="mt-s" />

    <div v-if="!list.length" class="empty">{{ t('guide.none') }}</div>
    <ol v-else class="glist">
      <li v-for="(img, i) in list" :key="img.id" class="gitem" :class="{ over: overIndex === i }" draggable="true"
        @dragstart="dragFrom = i" @dragover.prevent="overIndex = i" @dragleave="overIndex = null" @drop.prevent="drop(i)" @dragend="overIndex = null">
        <span class="handle" :aria-label="t('guide.drag')" :title="t('guide.drag')"><HolderOutlined /></span>
        <a :href="img.url" target="_blank" rel="noopener" class="thumb"><img :src="img.url" :alt="img.caption_en || ''" loading="lazy" /></a>
        <div class="caps">
          <a-input v-model:value="img.caption_en" :placeholder="t('guide.caption_en')" size="small" :maxlength="200" dir="ltr" @change="dirty[img.id] = true" @blur="saveCaption(img)" />
          <a-input v-model:value="img.caption_fa" :placeholder="t('guide.caption_fa')" size="small" :maxlength="200" dir="rtl" @change="dirty[img.id] = true" @blur="saveCaption(img)" />
        </div>
        <div class="ops">
          <a-button size="small" type="text" :disabled="i === 0" :aria-label="t('guide.up')" @click="move(i, -1)"><ArrowUpOutlined /></a-button>
          <a-button size="small" type="text" :disabled="i === list.length - 1" :aria-label="t('guide.down')" @click="move(i, 1)"><ArrowDownOutlined /></a-button>
          <a-button size="small" type="text" danger :aria-label="t('common.delete')" @click="remove(img)"><DeleteOutlined /></a-button>
        </div>
      </li>
    </ol>
  </a-card>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, HolderOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, upload } from '@/api'
import { useFeedback } from '@/composables'
import { num } from '@/utils/format'

const { t } = useI18n()
const { message, fail, confirm } = useFeedback()
const images = ref([])
const device = ref('iphone_app')
const guideUrl = ref('/g')
const maxMb = ref(3)
const uploading = ref(0)
const uploaded = ref(0)
const dragFrom = ref(null)
const overIndex = ref(null)
const dirty = reactive({})
const fileInput = ref(null)

const deviceOptions = computed(() => [
  { value: 'iphone_app', label: t('guide.iphone_app') }, { value: 'iphone_builtin', label: t('guide.iphone_builtin') },
  { value: 'android', label: 'Android' }, { value: 'windows', label: 'Windows' },
])
const list = computed(() => images.value.filter((i) => i.device === device.value).sort((a, b) => a.position - b.position || a.id - b.id))

async function load() {
  try {
    const d = await api.get('guide/')
    images.value = d.images
    guideUrl.value = d.guide_url
    maxMb.value = d.max_mb
  } catch (e) { fail(e) }
}

async function onFiles(e) {
  const files = [...(e.target.files || [])]
  e.target.value = ''
  const ok = files.filter((f) => {
    if (f.size > maxMb.value * 1024 * 1024) { message.error(t('guide.too_big', { name: f.name })); return false }
    return true
  })
  uploading.value = ok.length
  uploaded.value = 0
  for (const f of ok) {
    const form = new FormData()
    form.append('device', device.value)
    form.append('file', f)
    try {
      const img = await upload('guide/', form)
      images.value.push(img)
    } catch (err) {
      message.error(`${f.name}: ${err.message}`)
    }
    uploaded.value++
  }
  if (ok.length) message.success(t('guide.uploaded', { n: num(uploaded.value) }))
  uploading.value = 0
}

async function saveCaption(img) {
  if (!dirty[img.id]) return
  dirty[img.id] = false
  try { await api.patch(`guide/${img.id}/`, { caption_en: img.caption_en, caption_fa: img.caption_fa }) } catch (e) { fail(e) }
}

async function saveOrder(ordered) {
  ordered.forEach((img, i) => { img.position = i + 1 })
  try {
    await api.post('guide/reorder/', { device: device.value, ids: ordered.map((i) => i.id) })
  } catch (e) { fail(e); await load() }
}
function move(i, step) {
  const ordered = [...list.value]
  const [img] = ordered.splice(i, 1)
  ordered.splice(i + step, 0, img)
  saveOrder(ordered)
}
function drop(i) {
  overIndex.value = null
  if (dragFrom.value === null || dragFrom.value === i) return
  const ordered = [...list.value]
  const [img] = ordered.splice(dragFrom.value, 1)
  ordered.splice(i, 0, img)
  dragFrom.value = null
  saveOrder(ordered)
}
async function remove(img) {
  if (!(await confirm({ title: t('guide.delete_q'), okType: 'danger', okText: t('common.delete') }))) return
  try {
    message.success((await api.del(`guide/${img.id}/`)).message)
    images.value = images.value.filter((i) => i.id !== img.id)
  } catch (e) { fail(e) }
}
onMounted(load)
</script>

<style scoped>
.guide-card { grid-column: 1 / -1; }
.gdev { display: grid !important; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 6px; width: 100%; }
.gdev :deep(.ant-radio-button-wrapper) { border-radius: 8px !important; border-inline-start-width: 1px !important; }
.gdev :deep(.ant-radio-button-wrapper::before) { display: none; }
.gdev :deep(.ant-radio-button-wrapper) { height: auto; min-height: 32px; line-height: 1.3; padding: 6px 4px; text-align: center; white-space: normal;
  display: flex; align-items: center; justify-content: center; min-width: 0; }
@media (max-width: 600px) { .gdev { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.file-input { display: none; }
.glist { list-style: none; margin: 12px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.gitem { display: grid; grid-template-columns: 20px 96px minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 8px;
  border: 1px solid var(--line); border-radius: 10px; background: var(--soft); }
.gitem.over { border-color: var(--brand); border-style: dashed; }
.handle { cursor: grab; color: var(--muted); display: grid; place-items: center; }
.thumb img { width: 96px; height: 64px; object-fit: cover; border-radius: 6px; display: block; background: #fff; }
.caps { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.ops { display: flex; flex-direction: column; }
@media (max-width: 520px) {
  .gitem { grid-template-columns: 16px 64px minmax(0, 1fr); }
  .thumb img { width: 64px; height: 48px; }
  .ops { grid-column: 1 / -1; flex-direction: row; justify-content: flex-end; }
}
</style>
