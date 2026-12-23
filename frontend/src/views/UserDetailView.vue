<template>
  <div class="page">
    <div class="page-head">
      <a-button type="text" :aria-label="t('common.back')" @click="router.push({ name: 'users' })"><ArrowLeftOutlined class="flip" /></a-button>
      <h1 class="ltr">{{ d?.user.username || '…' }}</h1>
      <template v-if="d">
        <LoginIcons :user="d.user" />
        <StatusTag :status="d.user.status" :label="d.user.status_label" />
        <span class="dot" :class="{ on: d.user.online > 0 }"></span>
      </template>
      <div class="spacer"></div>
      <a-button v-if="d" type="primary" data-test="open-share" @click="ui.openDelivery(d.user.id)"><ShareIcon /> {{ t('users.share') }}</a-button>
    </div>

    <a-skeleton v-if="!d" active :paragraph="{ rows: 10 }" />
    <template v-else>
      <a-alert v-if="d.cert_off" type="warning" show-icon class="mb" :message="t('detail.cert_off')">
        <template #description><code class="ltr">{{ d.enable_cert }}</code></template>
      </a-alert>
      <a-alert v-if="d.user.last_error" type="error" show-icon class="mb" :message="t('detail.server_error')" :description="d.user.last_error" />

      <div class="actions-bar row wrap">
        <a-button @click="actions.act(d.user, 'extend', { days: 30 })"><CalendarOutlined /> {{ t('actions.extend30') }}</a-button>
        <a-button @click="actions.askAmount('extend', d.user)">{{ t('actions.extend') }}</a-button>
        <a-button :disabled="d.user.traffic_limit === null" @click="actions.askAmount('traffic', d.user)"><CloudUploadOutlined /> {{ t('actions.add_traffic') }}</a-button>
        <a-button @click="actions.resetUsage(d.user)"><ReloadOutlined /> {{ t('actions.reset_usage') }}</a-button>
        <a-button @click="actions.toggle(d.user)"><PoweroffOutlined /> {{ d.user.status === 'disabled' ? t('actions.enable') : t('actions.disable') }}</a-button>
        <a-button danger @click="remove"><DeleteOutlined /> {{ t('common.delete') }}</a-button>
      </div>

      <div class="two-col mt">
        <a-card :title="t('detail.overview')" size="small">
          <dl class="kv">
            <dt>{{ t('users.col_usage') }}</dt><dd><UsageBar :user="d.user" /></dd>
            <dt>{{ t('users.col_expiry') }}</dt><dd><ExpiryBar :user="d.user" /></dd>
            <dt>{{ t('limits.devices') }}</dt><dd class="num">{{ d.user.max_devices ? t('users.devices_of', { n: num(d.user.online), m: num(d.user.max_devices) }) : t('users.devices', { n: num(d.user.online) }, d.user.online) }}</dd>
            <dt>{{ t('limits.reset') }}</dt><dd>{{ t('reset.' + d.user.reset_interval) }}<span v-if="d.user.next_reset_at" class="muted"> · {{ date(d.user.next_reset_at) }}</span></dd>
            <dt>{{ t('detail.last_seen') }}</dt><dd>{{ ago(d.user.last_seen) }}</dd>
            <dt>{{ t('detail.created') }}</dt><dd>{{ date(d.user.created_at) }}</dd>
            <template v-if="d.user.has_cert && d.secrets.p12_password">
              <dt>{{ t('detail.p12_password') }}</dt><dd><CopyField :label="t('detail.file')" :value="d.secrets.p12_password" secret /></dd>
            </template>
          </dl>
        </a-card>
        <a-card :title="t('detail.link')" size="small">
          <div class="link-row">
            <div v-if="qr" class="qr" v-html="qr"></div>
            <div class="grow">
              <p class="muted small">{{ t('delivery.link_warning') }}</p>
              <a-button block class="mt-s" @click="ui.openDelivery(d.user.id)"><ShareIcon /> {{ t('users.share') }}</a-button>
              <a-button v-if="!d.user.short_link" block type="primary" ghost class="mt-s" data-test="shorten" @click="actions.shorten(d.user)"><ScissorOutlined /> {{ t('actions.shorten') }}</a-button>
              <a-button block class="mt-s" @click="regenerate"><SyncOutlined /> {{ t('detail.new_link') }}</a-button>
            </div>
          </div>
        </a-card>
      </div>

      <div class="two-col mt">
        <a-card :title="t('detail.edit')" size="small">
          <a-form layout="vertical" @submit.prevent="save">
            <a-form-item :label="t('create.login_type')" v-bind="state('login_type')">
              <a-radio-group v-model:value="form.login_type" class="login-types">
                <a-radio-button value="eap" :disabled="!can('eap')">{{ t('login.eap_short') }}</a-radio-button>
                <a-radio-button value="cert" :disabled="!can('cert')">{{ t('login.cert_short') }}</a-radio-button>
                <a-radio-button value="both" :disabled="!can('eap') || !can('cert')">{{ t('login.both') }}</a-radio-button>
              </a-radio-group>
              <div class="hint">{{ t('detail.login_change_help') }}</div>
            </a-form-item>
            <a-form-item v-if="form.login_type !== 'cert'" :label="t('create.password')" v-bind="state('password')">
              <a-input-password v-model:value="form.password" class="ltr" autocomplete="off" :visibility-toggle="true" />
              <div class="hint">{{ t('detail.password_help') }}</div>
            </a-form-item>
            <LimitsFields v-model="form" :errors="errors" :days-label="t('detail.days_left')" />
            <a-form-item>
              <a-checkbox v-model:checked="form.enabled">{{ t('detail.enabled') }}</a-checkbox>
              <a-checkbox v-model:checked="form.reset_usage">{{ t('detail.reset_usage') }}</a-checkbox>
            </a-form-item>
            <a-alert v-if="errors.__all__" type="error" :message="errors.__all__.join(' ')" class="mb" />
            <a-button type="primary" html-type="submit" :loading="saving" data-test="save-user">{{ t('common.save') }}</a-button>
          </a-form>
        </a-card>
        <div class="stack">
          <a-card :title="t('detail.usage_30')" size="small"><UsageChart :data="d.chart" /></a-card>
          <a-card :title="t('detail.sessions')" size="small">
            <div v-if="!d.sessions.length" class="empty">{{ t('detail.no_sessions') }}</div>
            <div v-for="s in d.sessions" :key="s.ike_id" class="sess row">
              <a-tag>{{ s.method }}</a-tag>
              <span class="ltr small">{{ s.virtual_ip }}</span>
              <span class="ltr small muted ellipsis">{{ s.remote_host }}</span>
              <div class="grow"></div>
              <span class="small muted nowrap">{{ ago(s.started) }}</span>
              <a-button size="small" danger @click="disconnect(s)">{{ t('live.disconnect') }}</a-button>
            </div>
          </a-card>
        </div>
      </div>
    </template>
    <AmountModal v-model:open="actions.amount.value.open" v-bind="amountProps" @submit="actions.onAmount" />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import {
  ArrowLeftOutlined, CalendarOutlined, CloudUploadOutlined, DeleteOutlined, PoweroffOutlined, ReloadOutlined, ScissorOutlined, SyncOutlined,
} from '@ant-design/icons-vue'
import AmountModal from '@/components/AmountModal.vue'
import ShareIcon from '@/components/ShareIcon.vue'
import CopyField from '@/components/CopyField.vue'
import ExpiryBar from '@/components/ExpiryBar.vue'
import LimitsFields from '@/components/LimitsFields.vue'
import LoginIcons from '@/components/LoginIcons.vue'
import StatusTag from '@/components/StatusTag.vue'
import UsageBar from '@/components/UsageBar.vue'
import UsageChart from '@/components/UsageChart.vue'
import { api } from '@/api'
import { useFeedback } from '@/composables'
import { useSession } from '@/stores/session'
import { useUi } from '@/stores/ui'
import { useUserActions } from '@/userActions'
import { ago, date, num } from '@/utils/format'

const props = defineProps({ id: { type: String, required: true } })
const { t } = useI18n()
const router = useRouter()
const session = useSession()
const ui = useUi()
const { message, fail, confirm } = useFeedback()
const d = ref(null)
const qr = ref('')
const form = reactive({})
const errors = ref({})
const saving = ref(false)
const actions = useUserActions(() => load())

const can = (m) => (d.value?.methods || []).includes(m) || (m === 'eap' ? d.value?.user.has_eap : d.value?.user.has_cert)
const amountProps = computed(() => (actions.amount.value.kind === 'extend'
  ? { title: t('actions.extend'), unit: t('units.days'), presets: session.settings.days_presets || [30], initial: 30, min: 1, max: 3650, step: 1 }
  : { title: t('actions.add_traffic'), unit: 'GB', presets: session.settings.gb_presets || [10], initial: 10, min: 0.1, max: 100000, step: 0.5 }))

async function load() {
  try {
    d.value = await api.get(`users/${props.id}/`)
    Object.assign(form, d.value.initial)
    qr.value = (await api.get(`users/${props.id}/qr/`)).svg
  } catch (e) {
    if (e.status === 404) router.replace({ name: 'users' })
    fail(e)
  }
}
function state(name) {
  const e = errors.value[name]
  return e ? { validateStatus: 'error', help: e.join(' ') } : {}
}
async function save() {
  saving.value = true
  errors.value = {}
  try {
    const res = await api.put(`users/${props.id}/`, { ...form })
    message.success(res.message)
    ui.usersChanged()
    await load()
  } catch (e) {
    if (e.status === 400) { errors.value = e.errors; message.error(e.message) } else fail(e)
  } finally { saving.value = false }
}
async function remove() {
  if (await actions.remove(d.value.user)) router.push({ name: 'users' })
}
async function regenerate() {
  const ok = await confirm({ title: t('detail.new_link_q'), content: t('detail.new_link_text'), okType: 'danger' })
  if (ok) await actions.act(d.value.user, 'regenerate_link')
}
async function disconnect(s) {
  try {
    const res = await api.post('live/disconnect/', { ike_id: s.ike_id, started: s.started })
    message.success(res.message)
  } catch (e) { fail(e) }
}
onMounted(load)
watch(() => props.id, load)
</script>

<style scoped>
.actions-bar { gap: 8px; }
.flip { transform: scaleX(var(--flip, 1)); }
:global(html[dir='rtl']) .flip { --flip: -1; }
.hint { color: var(--muted); font-size: 12px; margin-top: 8px; line-height: 1.5; overflow-wrap: anywhere; }
.link-row { display: flex; gap: 14px; align-items: flex-start; }
.qr { flex: none; background: #fff; border-radius: 10px; padding: 4px; border: 1px solid var(--line); }
.qr :deep(svg) { width: 140px; height: 140px; display: block; }
.sess { padding: 6px 0; border-bottom: 1px solid var(--line); }
.sess:last-child { border-bottom: 0; }
.kv :deep(.cf) { padding: 4px 8px; }
@media (max-width: 520px) { .link-row { flex-direction: column; align-items: center; } .link-row .grow { width: 100%; } }
</style>
