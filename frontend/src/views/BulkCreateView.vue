<template>
  <div class="page narrow">
    <div class="page-head">
      <a-button type="text" :aria-label="t('common.back')" @click="router.push({ name: 'users' })"><ArrowLeftOutlined class="flip" /></a-button>
      <h1>{{ t('nav.bulk') }}</h1>
    </div>
    <a-card size="small">
      <a-skeleton v-if="!ready" active />
      <a-form v-else layout="vertical" @submit.prevent="save">
        <div class="grid4">
          <a-form-item :label="t('bulk.prefix')" v-bind="state('prefix')"><a-input v-model:value="form.prefix" class="ltr" name="prefix" /></a-form-item>
          <a-form-item :label="t('bulk.count')" v-bind="state('count')"><a-input-number v-model:value="form.count" :min="1" :max="200" class="full ltr" name="count" /></a-form-item>
          <a-form-item :label="t('bulk.start')" v-bind="state('start')"><a-input-number v-model:value="form.start" :min="0" :max="999999" class="full ltr" /></a-form-item>
          <a-form-item :label="t('bulk.padding')" v-bind="state('padding')"><a-input-number v-model:value="form.padding" :min="0" :max="8" class="full ltr" /></a-form-item>
        </div>
        <p class="muted small">{{ t('bulk.preview') }} <span class="ltr">{{ preview }}</span></p>
        <a-form-item :label="t('create.login_type')" v-bind="state('login_type')">
          <a-radio-group v-model:value="form.login_type" class="login-types">
            <a-radio-button value="eap" :disabled="!has('eap')">{{ t('login.eap_short') }}</a-radio-button>
            <a-radio-button value="cert" :disabled="!has('cert')">{{ t('login.cert_short') }}</a-radio-button>
            <a-radio-button value="both" :disabled="!has('eap') || !has('cert')">{{ t('login.both') }}</a-radio-button>
          </a-radio-group>
          <div v-if="!has('cert')" class="hint">{{ t('create.cert_off') }} <code class="ltr">{{ session.server.enable_cert }}</code></div>
        </a-form-item>
        <LimitsFields v-model="form" :errors="errors" />
        <a-alert v-if="errors.__all__" type="error" :message="errors.__all__.join(' ')" class="mb" />
        <a-button type="primary" html-type="submit" :loading="saving" data-test="bulk-save">{{ t('bulk.create_n', { n: num(form.count || 0) }) }}</a-button>
      </a-form>
    </a-card>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { ArrowLeftOutlined } from '@ant-design/icons-vue'
import LimitsFields from '@/components/LimitsFields.vue'
import { api } from '@/api'
import { useFeedback } from '@/composables'
import { useSession } from '@/stores/session'
import { useUi } from '@/stores/ui'
import { num } from '@/utils/format'

const { t } = useI18n()
const router = useRouter()
const session = useSession()
const ui = useUi()
const { message, fail } = useFeedback()
const ready = ref(false)
const saving = ref(false)
const errors = ref({})
const s = session.settings
const form = reactive({
  prefix: 'user', count: 10, start: 1, padding: 2, login_type: s.login_default || 'eap', days: s.default_days ?? null,
  first_use: !!s.first_use_default, traffic_gb: s.default_gb ?? null, max_devices: s.default_devices ?? null, reset_interval: 'none', note: '',
})
const methods = computed(() => session.meta?.create_methods || [])
const has = (m) => methods.value.includes(m)
const name = (i) => (form.prefix || '') + String((form.start || 0) + i).padStart(form.padding || 0, '0')
const preview = computed(() => {
  const n = form.count || 0
  if (!n) return ''
  return n <= 3 ? Array.from({ length: n }, (_x, i) => name(i)).join(', ') : `${name(0)}, ${name(1)} … ${name(n - 1)}`
})
function state(field) {
  const e = errors.value[field]
  return e ? { validateStatus: 'error', help: e.join(' ') } : {}
}
onMounted(async () => {
  try { Object.assign(form, await api.get('users/bulk/')) } catch (e) { fail(e) }
  ready.value = true
})
async function save() {
  saving.value = true
  errors.value = {}
  try {
    const res = await api.post('users/bulk/', { ...form })
    message.success(res.message)
    ui.usersChanged()
    router.push({ name: 'batch', params: { batch: res.batch } })
  } catch (e) {
    if (e.status === 400) { errors.value = e.errors; message.error(e.message) } else fail(e)
  } finally { saving.value = false }
}
</script>

<style scoped>
.narrow { max-width: 760px; }
.grid4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.full { width: 100%; }
.hint { color: var(--muted); font-size: 12px; margin-top: 4px; }
.login-types { display: flex; width: 100%; }
.login-types :deep(.ant-radio-button-wrapper) { flex: 1 1 0; text-align: center; padding-inline: 6px; }
:global(html[dir='rtl']) .flip { transform: scaleX(-1); }
@media (max-width: 600px) { .grid4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
