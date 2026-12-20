<template>
  <a-drawer :open="ui.createOpen" :title="t('users.new')" :placement="placement" :height="isMobile ? '92%' : undefined"
    :width="isMobile ? undefined : 480" :class="{ sheet: isMobile }" destroy-on-close @close="ui.createOpen = false">
    <a-form layout="vertical" class="create-form" @submit.prevent="save">
      <a-alert v-if="!methods.length" type="error" show-icon :message="t('create.no_methods')" class="mb" />
      <a-form-item :label="t('create.username')" v-bind="state('username')">
        <div class="row">
          <a-input v-model:value="form.username" class="ltr grow" autocomplete="off" spellcheck="false" name="username" />
          <a-button :loading="nextLoading" @click="nextName">{{ t('create.next') }}</a-button>
        </div>
      </a-form-item>
      <a-form-item :label="t('create.login_type')" v-bind="state('login_type')">
        <a-radio-group v-model:value="form.login_type" class="login-types">
          <a-radio-button value="eap" :disabled="!has('eap')">{{ t('login.eap_short') }}</a-radio-button>
          <a-radio-button value="cert" :disabled="!has('cert')">{{ t('login.cert_short') }}</a-radio-button>
          <a-radio-button value="both" :disabled="!has('eap') || !has('cert')">{{ t('login.both') }}</a-radio-button>
        </a-radio-group>
        <div v-if="!has('cert')" class="hint">{{ t('create.cert_off') }} <code class="ltr">{{ session.server.enable_cert }}</code></div>
      </a-form-item>
      <a-form-item v-if="form.login_type !== 'cert'" :label="t('create.password')" v-bind="state('password')">
        <a-input v-model:value="form.password" class="ltr" autocomplete="off" spellcheck="false" :placeholder="t('create.password_auto')"
          :inputmode="session.settings.numeric_passwords ? 'numeric' : 'text'" name="password" />
        <div class="hint">{{ session.settings.numeric_passwords ? t('create.password_help_numeric', { n: num(session.settings.password_length) }) : t('create.password_help', { n: num(session.settings.password_length) }) }}</div>
      </a-form-item>
      <LimitsFields v-model="form" :errors="errors" />
      <a-alert v-if="errors.__all__" type="error" :message="errors.__all__.join(' ')" class="mb" />
    </a-form>
    <template #footer>
      <div class="row">
        <a-button class="grow" @click="ui.createOpen = false">{{ t('common.cancel') }}</a-button>
        <a-button class="grow" type="primary" :loading="saving" :disabled="!methods.length" data-test="create-save" @click="save">{{ t('create.save') }}</a-button>
      </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import LimitsFields from '@/components/LimitsFields.vue'
import { api } from '@/api'
import { useFeedback, useIsMobile } from '@/composables'
import { useSession } from '@/stores/session'
import { useUi } from '@/stores/ui'
import { num } from '@/utils/format'

const { t } = useI18n()
const ui = useUi()
const session = useSession()
const isMobile = useIsMobile()
const { message, fail } = useFeedback()
const placement = computed(() => (isMobile.value ? 'bottom' : session.isFa ? 'left' : 'right'))
const methods = computed(() => session.meta?.create_methods || [])
const has = (m) => methods.value.includes(m)

const blank = () => {
  const s = session.settings
  return {
    username: '', password: '', login_type: s.login_default || 'eap',
    days: s.default_days ?? null, first_use: !!s.first_use_default, traffic_gb: s.default_gb ?? null,
    max_devices: s.default_devices ?? null, reset_interval: 'none', note: '',
  }
}
const form = reactive(blank())
const errors = ref({})
const saving = ref(false)
const nextLoading = ref(false)

async function nextName() {
  nextLoading.value = true
  try { form.username = (await api.get('users/next-name/')).username } catch (e) { fail(e) } finally { nextLoading.value = false }
}

watch(() => ui.createOpen, (open) => {
  if (!open) return
  Object.assign(form, blank())
  errors.value = {}
  nextName()
})

function state(name) {
  const e = errors.value[name]
  return e ? { validateStatus: 'error', help: e.join(' ') } : {}
}

async function save() {
  saving.value = true
  errors.value = {}
  try {
    const payload = await api.post('users/', { ...form })
    message.success(payload.message_toast)
    ui.createOpen = false
    ui.usersChanged()
    ui.openDelivery(payload)
  } catch (e) {
    if (e.status === 400) {
      errors.value = e.errors
      message.error(e.message)
    } else fail(e)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.hint { color: var(--muted); font-size: 12px; margin-top: 4px; }
.hint code { font-size: 11.5px; background: var(--soft); padding: 1px 6px; border-radius: 5px; }
.login-types { display: flex; width: 100%; }
.login-types :deep(.ant-radio-button-wrapper) { flex: 1 1 0; text-align: center; padding-inline: 6px; }
</style>
