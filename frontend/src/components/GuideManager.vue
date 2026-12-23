<template>
  <a-card size="small" :title="t('guide.title')" class="guide-card" data-test="guide-manager">
    <p class="muted small">{{ t('guide.help') }} <a :href="guideUrl" target="_blank" rel="noopener" class="ltr">{{ guideUrl }}</a></p>
    <a-radio-group v-model:value="method" button-style="solid" class="gdev" data-test="guide-method">
      <a-radio-button v-for="m in methods" :key="m.key" :value="m.key">{{ methodLabel(m.key) }}</a-radio-button>
    </a-radio-group>
    <p class="muted small mt-s">{{ t('guide.limits', { n: num(maxMb) }) }}</p>
    <a-progress v-if="uploading" :percent="Math.round((100 * uploaded) / uploading)" size="small" class="mt-s" />
    <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/webp" multiple class="file-input" data-test="guide-file" @change="onFiles" />

    <ol class="gsteps">
      <li v-for="(st, n) in currentSlots" :key="st.key" class="gstep" :class="{ overview: st.lang }" :data-test="`guide-step-${st.key || 'main'}`">
        <div class="gstep-head">
          <span v-if="st.lang" class="gstep-n ov" aria-hidden="true">▦</span>
          <span v-else class="gstep-n">{{ num(n + 1 - overviewCount) }}</span>
          <b class="grow">{{ st.lang ? t(`guide.overview_${st.lang}`) : stepLabel(method, st) }}</b>
          <a-tag v-if="usesDefaults(st)" color="blue" data-test="uses-default">{{ t('guide.default_tag') }}</a-tag>
          <a-button v-if="st.defaults.length && images(method, st.key).length" size="small" data-test="reset-default" @click="resetStep(st)"><UndoOutlined /> {{ t('guide.reset') }}</a-button>
          <a-button size="small" :loading="uploading > 0 && target.step === st.key" @click="pick(st.key)"><UploadOutlined /> {{ usesDefaults(st) ? t('guide.replace') : t('guide.add') }}</a-button>
        </div>
        <div v-if="usesDefaults(st)" class="gdefaults" data-test="guide-defaults">
          <a v-for="(d, i) in st.defaults" :key="i" :href="d.url" target="_blank" rel="noopener" class="thumb"><img :src="d.url" alt="" loading="lazy" /></a>
          <p class="muted small">{{ t('guide.default_help') }}</p>
        </div>
        <ol v-if="images(method, st.key).length" class="glist">
          <li v-for="(img, i) in images(method, st.key)" :key="img.id" class="gitem" :class="{ over: over === img.id }" draggable="true"
            @dragstart="drag = { step: st.key, i }" @dragover.prevent="over = img.id" @dragleave="over = null" @drop.prevent="drop(st.key, i)" @dragend="over = null">
            <span class="handle" :aria-label="t('guide.drag')" :title="t('guide.drag')"><HolderOutlined /></span>
            <a :href="img.url" target="_blank" rel="noopener" class="thumb"><img :src="img.url" :alt="img.caption_en || ''" loading="lazy" /></a>
            <div class="caps">
              <a-input v-model:value="img.caption_en" :placeholder="t('guide.caption_en')" size="small" :maxlength="200" dir="ltr" @change="dirty[img.id] = true" @blur="saveCaption(img)" />
              <a-input v-model:value="img.caption_fa" :placeholder="t('guide.caption_fa')" size="small" :maxlength="200" dir="rtl" @change="dirty[img.id] = true" @blur="saveCaption(img)" />
            </div>
            <div class="ops">
              <a-button size="small" type="text" :disabled="i === 0" :aria-label="t('guide.up')" @click="move(st.key, i, -1)"><ArrowUpOutlined /></a-button>
              <a-button size="small" type="text" :disabled="i === images(method, st.key).length - 1" :aria-label="t('guide.down')" @click="move(st.key, i, 1)"><ArrowDownOutlined /></a-button>
              <a-button size="small" type="text" danger :aria-label="t('common.delete')" @click="remove(img)"><DeleteOutlined /></a-button>
            </div>
          </li>
        </ol>
        <p v-else-if="!st.defaults.length" class="muted small none">{{ st.lang ? t('guide.overview_help') : t('guide.none_step') }}</p>
      </li>
    </ol>

    <div v-if="oldImages.length" class="old" data-test="guide-old">
      <div class="section-title">{{ t('guide.old_title') }}</div>
      <p class="muted small">{{ t('guide.old_help') }}</p>
      <ol class="glist">
        <li v-for="img in oldImages" :key="img.id" class="gitem old-item">
          <span></span>
          <a :href="img.url" target="_blank" rel="noopener" class="thumb"><img :src="img.url" :alt="img.caption_en || ''" loading="lazy" /></a>
          <a-select :placeholder="t('guide.move_to')" :options="slotOptions" size="small" class="move" @change="(v) => moveTo(img, v)" />
          <div class="ops"><a-button size="small" type="text" danger :aria-label="t('common.delete')" @click="remove(img)"><DeleteOutlined /></a-button></div>
        </li>
      </ol>
    </div>
  </a-card>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, HolderOutlined, UndoOutlined, UploadOutlined } from '@ant-design/icons-vue'
import { api, upload } from '@/api'
import { useFeedback } from '@/composables'
import { num } from '@/utils/format'

const { t, te } = useI18n()
const { message, fail, confirm } = useFeedback()
const all = ref([])
const methods = ref([])
const oldDevices = ref([])
const method = ref('ios-brooog')
const guideUrl = ref('/g')
const maxMb = ref(3)
const uploading = ref(0)
const uploaded = ref(0)
const target = reactive({ device: '', step: '' })
const drag = ref(null)
const over = ref(null)
const dirty = reactive({})
const fileInput = ref(null)

// the labels come from the admin app's own language files (the API sends English fallbacks)
const k = (key) => key.replace('-', '_')
const methodLabel = (key) => (te(`guide.m.${k(key)}`) ? t(`guide.m.${k(key)}`) : methods.value.find((m) => m.key === key)?.label || key)
const stepLabel = (m, st) => (te(`guide.s.${k(m)}.${st.key || 'main'}`) ? t(`guide.s.${k(m)}.${st.key || 'main'}`) : st.label)
const currentMethod = computed(() => methods.value.find((m) => m.key === method.value))
// «Overview image (FA)» / «(EN)»: one picture of all steps per language, then the steps
const overviewCount = computed(() => currentMethod.value?.overviews?.length || 0)
const currentSlots = computed(() => [...(currentMethod.value?.overviews || []), ...(currentMethod.value?.steps || [])])
const oldKeys = computed(() => new Set(oldDevices.value.map((d) => d.key)))
const oldImages = computed(() => all.value.filter((i) => oldKeys.value.has(i.device)))
const slotOptions = computed(() => methods.value.flatMap((m) => m.steps.map((st, n) => ({
  value: `${m.key}|${st.key}`, label: `${methodLabel(m.key)} · ${num(n + 1)}. ${stepLabel(m.key, st)}`,
}))))

function images(device, step) {
  return all.value.filter((i) => i.device === device && (i.step || '') === step).sort((a, b) => a.position - b.position || a.id - b.id)
}

// a step shows the pictures shipped with the panel until the admin adds their own
const usesDefaults = (st) => st.defaults.length > 0 && images(method.value, st.key).length === 0
async function resetStep(st) {
  if (!(await confirm({ title: t('guide.reset_q'), content: t('guide.reset_text'), okType: 'danger', okText: t('guide.reset') }))) return
  try {
    message.success((await api.post('guide/reset/', { device: method.value, step: st.key })).message)
    all.value = all.value.filter((i) => !(i.device === method.value && (i.step || '') === st.key))
  } catch (e) { fail(e) }
}

async function load() {
  try {
    const d = await api.get('guide/')
    all.value = d.images
    methods.value = d.methods
    oldDevices.value = d.old_devices
    guideUrl.value = d.guide_url
    maxMb.value = d.max_mb
  } catch (e) { fail(e) }
}

function pick(step) {
  target.device = method.value
  target.step = step
  fileInput.value.click()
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
    form.append('device', target.device)
    form.append('step', target.step)
    form.append('file', f)
    try {
      all.value.push(await upload('guide/', form))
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

async function saveOrder(step, ordered) {
  ordered.forEach((img, i) => { img.position = i + 1 })
  try {
    await api.post('guide/reorder/', { device: method.value, step, ids: ordered.map((i) => i.id) })
  } catch (e) { fail(e); await load() }
}
function move(step, i, by) {
  const ordered = [...images(method.value, step)]
  const [img] = ordered.splice(i, 1)
  ordered.splice(i + by, 0, img)
  saveOrder(step, ordered)
}
function drop(step, i) {
  over.value = null
  const from = drag.value
  drag.value = null
  if (!from || from.step !== step || from.i === i) return  // pictures move within their own step
  const ordered = [...images(method.value, step)]
  const [img] = ordered.splice(from.i, 1)
  ordered.splice(i, 0, img)
  saveOrder(step, ordered)
}
async function moveTo(img, value) {
  const [device, step] = value.split('|')
  try {
    const res = await api.patch(`guide/${img.id}/`, { device, step })
    Object.assign(img, res)
    message.success(res.message)
  } catch (e) { fail(e) }
}
async function remove(img) {
  if (!(await confirm({ title: t('guide.delete_q'), okType: 'danger', okText: t('common.delete') }))) return
  try {
    message.success((await api.del(`guide/${img.id}/`)).message)
    all.value = all.value.filter((i) => i.id !== img.id)
  } catch (e) { fail(e) }
}
onMounted(load)
</script>

<style scoped>
.guide-card { grid-column: 1 / -1; }
.gdev { display: grid !important; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; width: 100%; }
.gdev :deep(.ant-radio-button-wrapper) { border-radius: 8px !important; border-inline-start-width: 1px !important; }
.gdev :deep(.ant-radio-button-wrapper::before) { display: none; }
.gdev :deep(.ant-radio-button-wrapper) { height: auto; min-height: 32px; line-height: 1.3; padding: 6px 4px; text-align: center; white-space: normal;
  display: flex; align-items: center; justify-content: center; min-width: 0; }
@media (max-width: 760px) { .gdev { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.file-input { display: none; }
.gsteps { list-style: none; margin: 12px 0 0; padding: 0; display: flex; flex-direction: column; gap: 12px; }
.gstep { border: 1px solid var(--line); border-radius: 10px; padding: 10px; }
.gstep-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.gstep-head .grow { flex: 1; min-width: 0; }
.gstep-n { width: 24px; height: 24px; border-radius: 50%; background: var(--brand); color: #fff; display: grid; place-items: center; font-size: 12px; font-weight: 700; flex: none; }
.gstep.overview { background: var(--soft); }
.gstep-n.ov { background: var(--muted); }
.none { margin: 6px 0 0; }
.gdefaults { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
.gdefaults .thumb img { width: 54px; height: 72px; }
.gdefaults p { margin: 0; flex-basis: 100%; }
.glist { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.gitem { display: grid; grid-template-columns: 20px 96px minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 8px;
  border: 1px solid var(--line); border-radius: 10px; background: var(--soft); }
.gitem.over { border-color: var(--brand); border-style: dashed; }
.handle { cursor: grab; color: var(--muted); display: grid; place-items: center; }
.thumb img { width: 96px; height: 64px; object-fit: cover; border-radius: 6px; display: block; background: #fff; }
.caps { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.ops { display: flex; flex-direction: column; }
.move { width: 100%; min-width: 0; }
.old { margin-top: 8px; }
@media (max-width: 520px) {
  .gitem { grid-template-columns: 16px 64px minmax(0, 1fr); }
  .thumb img { width: 64px; height: 48px; }
  .ops { grid-column: 1 / -1; flex-direction: row; justify-content: flex-end; }
}
</style>
