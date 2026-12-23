<template>
  <div class="page">
    <div class="page-head"><h1>{{ t('nav.settings') }}</h1></div>
    <a-skeleton v-if="!d" active :paragraph="{ rows: 12 }" />
    <div v-else class="settings-grid">
      <a-card size="small" :title="t('settings.access')">
        <dl class="kv mb">
          <dt>{{ t('settings.current_address') }}</dt><dd class="ltr">{{ d.access.url }}</dd>
          <dt>{{ t('settings.port') }}</dt><dd class="ltr">{{ d.access.port }}</dd>
          <dt>{{ t('settings.protocol') }}</dt><dd>{{ d.access.scheme === 'https' ? 'HTTPS ✓' : t('settings.http') }}</dd>
        </dl>
        <a-alert v-if="d.last_request" class="mb" show-icon :type="d.last_request.state === 'failed' ? 'error' : d.last_request.state === 'pending' ? 'warning' : 'info'"
          :message="t('settings.last_request', { s: d.last_request.state_label })" :description="d.last_request.message || (d.last_request.state === 'pending' ? t('settings.waiting_worker') : '')" />
        <a-form layout="vertical" @submit.prevent="saveAccess">
          <div class="two">
            <a-form-item :label="t('settings.port')" v-bind="st('access', 'port')"><a-input-number v-model:value="access.port" :min="1" :max="65535" class="full ltr" /></a-form-item>
            <a-form-item :label="t('settings.address')" v-bind="st('access', 'address')"><a-input v-model:value="access.address" class="ltr" :placeholder="d.access.host" /></a-form-item>
          </div>
          <div class="muted small">{{ t('settings.new_url') }}</div>
          <div class="newurl ltr">{{ newUrl }}</div>
          <p class="muted small">{{ t('settings.access_help') }}</p>
          <a-button type="primary" html-type="submit" :loading="busy === 'access'">{{ t('settings.apply_restart') }}</a-button>
        </a-form>
      </a-card>

      <a-card size="small" :title="t('settings.account')">
        <a-form layout="vertical" @submit.prevent="save('account', account)">
          <a-form-item :label="t('settings.admin_username')" v-bind="st('account', 'username')"><a-input v-model:value="account.username" class="ltr" autocomplete="username" /></a-form-item>
          <a-form-item :label="t('settings.current_password')" v-bind="st('account', 'current_password')"><a-input-password v-model:value="account.current_password" class="ltr" autocomplete="current-password" /></a-form-item>
          <a-form-item :label="t('settings.new_password')" v-bind="st('account', 'new_password')" :extra="t('settings.new_password_help')"><a-input-password v-model:value="account.new_password" class="ltr" autocomplete="new-password" /></a-form-item>
          <a-form-item :label="t('settings.repeat_password')" v-bind="st('account', 'new_password2')"><a-input-password v-model:value="account.new_password2" class="ltr" autocomplete="new-password" /></a-form-item>
          <a-button type="primary" html-type="submit" :loading="busy === 'account'">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <a-card size="small" :title="t('settings.new_users')">
        <a-form layout="vertical" @submit.prevent="save('defaults', defaults)">
          <h4 class="sub">{{ t('settings.usernames') }}</h4>
          <div class="two">
            <a-form-item :label="t('settings.prefix')" v-bind="st('defaults', 'username_prefix')"><a-input v-model:value="defaults.username_prefix" class="ltr" /></a-form-item>
            <a-form-item :label="t('settings.digits')" v-bind="st('defaults', 'username_digits')"><a-input-number v-model:value="defaults.username_digits" :min="1" :max="8" class="full ltr" /></a-form-item>
          </div>
          <p class="muted small">{{ t('settings.next_name') }} <span class="ltr">{{ d.next_name }}</span></p>
          <h4 class="sub">{{ t('settings.passwords') }}</h4>
          <a-form-item v-bind="st('defaults', 'numeric_passwords')"><a-checkbox v-model:checked="defaults.numeric_passwords">{{ t('settings.numeric') }}</a-checkbox></a-form-item>
          <a-form-item :label="t('settings.password_length')" v-bind="st('defaults', 'password_length')"><a-input-number v-model:value="defaults.password_length" :min="6" :max="12" class="full ltr" /></a-form-item>
          <h4 class="sub">{{ t('settings.limits') }}</h4>
          <a-form-item v-bind="st('defaults', 'first_use_default')"><a-checkbox v-model:checked="defaults.first_use_default">{{ t('settings.first_use_default') }}</a-checkbox></a-form-item>
          <a-form-item :label="t('settings.default_login')" v-bind="st('defaults', 'default_login')">
            <a-select v-model:value="defaults.default_login" :options="[{ value: 'eap', label: t('login.eap_short') }, { value: 'cert', label: t('login.cert_short') }, { value: 'both', label: t('login.both') }]" />
          </a-form-item>
          <div class="three">
            <a-form-item :label="t('limits.days')" v-bind="st('defaults', 'default_days')"><a-input-number v-model:value="defaults.default_days" :min="1" class="full ltr" /></a-form-item>
            <a-form-item :label="t('limits.traffic')" v-bind="st('defaults', 'default_gb')"><a-input-number v-model:value="defaults.default_gb" :min="0.1" :step="0.5" class="full ltr" /></a-form-item>
            <a-form-item :label="t('limits.devices')" v-bind="st('defaults', 'default_devices')"><a-input-number v-model:value="defaults.default_devices" :min="1" class="full ltr" /></a-form-item>
          </div>
          <a-form-item :label="t('settings.days_presets')" v-bind="st('defaults', 'days_presets')"><a-input v-model:value="defaults.days_presets" class="ltr" placeholder="7,30,60,90" /></a-form-item>
          <a-form-item :label="t('settings.gb_presets')" v-bind="st('defaults', 'gb_presets')"><a-input v-model:value="defaults.gb_presets" class="ltr" placeholder="10,30,50,100" /></a-form-item>
          <a-button type="primary" html-type="submit" :loading="busy === 'defaults'">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <a-card size="small" :title="t('settings.message')">
        <p class="muted small">{{ t('settings.message_help') }}</p>
        <a-form layout="vertical" @submit.prevent="save('message', msg)">
          <a-form-item :extra="t('settings.msg_android_help')"><a-checkbox v-model:checked="msg.message_android" data-test="msg-android">{{ t('settings.msg_android') }}</a-checkbox></a-form-item>
          <a-form-item><a-checkbox v-model:checked="msg.message_guide" data-test="msg-guide">{{ t('settings.msg_guide') }}</a-checkbox></a-form-item>
          <a-form-item><a-checkbox v-model:checked="msg.message_iphone" data-test="msg-iphone">{{ t('settings.msg_iphone') }}</a-checkbox></a-form-item>
          <a-form-item><a-checkbox v-model:checked="msg.message_status" data-test="msg-status">{{ t('settings.msg_status') }}</a-checkbox></a-form-item>
          <a-form-item :label="t('settings.msg_language')" :extra="t('settings.msg_language_help')" v-bind="st('message', 'message_language')">
            <a-select v-model:value="msg.message_language" :options="[{ value: 'fa', label: 'فارسی' }, { value: 'en', label: 'English' }, { value: 'panel', label: t('settings.same_as_panel') }]" />
          </a-form-item>
          <a-form-item :extra="t('settings.profile_password_help')"><a-checkbox v-model:checked="msg.profile_password">{{ t('settings.profile_password') }}</a-checkbox></a-form-item>
          <a-button type="primary" html-type="submit" :loading="busy === 'message'" data-test="save-message">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <a-card size="small" :title="t('settings.setup')" data-test="setup-settings">
        <p class="muted small">{{ t('settings.setup_help') }}</p>
        <a-form layout="vertical" @submit.prevent="save('setup', setupConf)">
          <a-form-item :label="t('settings.setup_ios')" v-bind="st('setup', 'setup_ios')">
            <a-radio-group v-model:value="setupConf.setup_ios" class="opt-grid" data-test="setup-ios">
              <a-radio-button value="brooog">{{ t('setup.ikev2_app') }}</a-radio-button><a-radio-button value="profile">{{ t('setup.profile') }}</a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-form-item :label="t('settings.setup_android')" v-bind="st('setup', 'setup_android')">
            <a-radio-group v-model:value="setupConf.setup_android" class="opt-grid" data-test="setup-android">
              <a-radio-button value="strongswan">{{ t('setup.strongswan') }}</a-radio-button><a-radio-button value="brooog">{{ t('setup.ikev2_app') }}</a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-form-item :label="t('settings.brand_name')" :extra="t('settings.brand_help')" v-bind="st('setup', 'brand_name')">
            <a-input v-model:value="setupConf.brand_name" :maxlength="40" data-test="brand-name" />
          </a-form-item>
          <a-form-item :label="t('settings.brand_format')">
            <a-radio-group v-model:value="setupConf.brand_with_username" class="opt-grid">
              <a-radio-button :value="false"><span class="ltr">{{ brandPreview(false) }}</span></a-radio-button>
              <a-radio-button :value="true"><span class="ltr">{{ brandPreview(true) }}</span></a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-button type="primary" html-type="submit" :loading="busy === 'setup'" data-test="save-setup">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <ApkManager />

      <a-card size="small" :title="t('settings.bruteforce')">
        <p class="muted small">{{ t('settings.bruteforce_help') }}</p>
        <div class="row mb">
          <span class="dot" :class="{ on: d.ike_limit.state === 'active' }"></span>
          <span v-if="d.ike_limit.state === 'active'">{{ t('settings.ike_active', { r: num(rate.ike_limit_rate), b: num(rate.ike_limit_burst) }) }}</span>
          <span v-else-if="d.ike_limit.state === 'off'">{{ t('settings.off') }}</span>
          <span v-else-if="d.ike_limit.state === 'error'">{{ t('settings.error') }} <span class="ltr small">{{ d.ike_limit.error }}</span></span>
          <span v-else>{{ t('settings.not_checked') }}</span>
        </div>
        <a-form layout="vertical" @submit.prevent="save('ratelimit', rate)">
          <a-form-item><a-checkbox v-model:checked="rate.ike_limit_enabled">{{ t('settings.ike_enabled') }}</a-checkbox></a-form-item>
          <div class="two">
            <a-form-item :label="t('settings.ike_rate')" v-bind="st('ratelimit', 'ike_limit_rate')"><a-input-number v-model:value="rate.ike_limit_rate" :min="1" :max="600" class="full ltr" /></a-form-item>
            <a-form-item :label="t('settings.ike_burst')" v-bind="st('ratelimit', 'ike_limit_burst')"><a-input-number v-model:value="rate.ike_limit_burst" :min="1" :max="1000" class="full ltr" /></a-form-item>
          </div>
          <p class="muted small">{{ t('settings.login_lockout') }}</p>
          <a-button type="primary" html-type="submit" :loading="busy === 'ratelimit'">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <a-card size="small" :title="t('settings.display')">
        <a-form layout="vertical" @submit.prevent="save('display', display)">
          <a-form-item :label="t('settings.language')">
            <a-radio-group :value="session.language" button-style="solid" @change="(e) => session.setLanguage(e.target.value)">
              <a-radio-button value="en">English</a-radio-button><a-radio-button value="fa">فارسی</a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-form-item :label="t('settings.theme')">
            <a-radio-group :value="session.theme" button-style="solid" @change="(e) => session.setTheme(e.target.value)">
              <a-radio-button value="light">{{ t('settings.light') }}</a-radio-button><a-radio-button value="dark">{{ t('settings.dark') }}</a-radio-button>
            </a-radio-group>
          </a-form-item>
          <a-form-item :extra="t('settings.jalali_help')"><a-checkbox v-model:checked="display.jalali">{{ t('settings.jalali') }}</a-checkbox></a-form-item>
          <a-form-item :label="t('settings.time_zone')" v-bind="st('display', 'time_zone')">
            <a-select v-model:value="display.time_zone" show-search :options="tzOptions" class="ltr" />
          </a-form-item>
          <a-form-item :label="t('settings.public_url')" v-bind="st('display', 'public_url')" :extra="t('settings.public_url_help')">
            <a-input v-model:value="display.public_url" class="ltr" placeholder="https://example.com:8090" />
          </a-form-item>
          <a-button type="primary" html-type="submit" :loading="busy === 'display'">{{ t('common.save') }}</a-button>
        </a-form>
      </a-card>

      <GuideManager />

      <a-card size="small" :title="t('settings.about')">
        <dl class="kv">
          <dt>{{ t('settings.version') }}</dt><dd class="ltr">{{ session.version }}</dd>
          <dt>{{ t('app.server') }}</dt><dd class="ltr">{{ session.server.address }}</dd>
          <dt>{{ t('settings.cert') }}</dt><dd>{{ session.server.cert_type || '–' }}<span v-if="session.server.cert_days_left !== null" class="muted"> · {{ t('users.days_left', { n: num(session.server.cert_days_left) }, session.server.cert_days_left) }}</span></dd>
          <dt>{{ t('settings.legacy') }}</dt><dd><a :href="PANEL.legacyPath">{{ t('settings.legacy_open') }}</a></dd>
        </dl>
      </a-card>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ApkManager from '@/components/ApkManager.vue'
import GuideManager from '@/components/GuideManager.vue'
import { api } from '@/api'
import { useFeedback } from '@/composables'
import { useSession } from '@/stores/session'
import { PANEL } from '@/panel'
import { num } from '@/utils/format'

const { t } = useI18n()
const session = useSession()
const { message, fail, confirm } = useFeedback()
const d = ref(null)
const busy = ref('')
const errors = ref({})
const access = reactive({ port: null, address: '' })
const account = reactive({ username: '', current_password: '', new_password: '', new_password2: '' })
const defaults = reactive({})
const msg = reactive({})
const setupConf = reactive({})
const rate = reactive({})
const display = reactive({})

const tzOptions = computed(() => (d.value?.timezones || []).map((z) => ({ value: z, label: z })))
const newUrl = computed(() => {
  if (!d.value) return ''
  const host = access.address || d.value.access.host
  return `${d.value.access.scheme}://${host}:${access.port || d.value.access.port}${PANEL.basePath}`
})

function brandPreview(withUser) {
  const brand = (setupConf.brand_name || '').trim() || 'VPN'
  return withUser ? `${brand} – user01` : brand
}
function pick(src, keys) { return Object.fromEntries(keys.map((k) => [k, src[k]])) }
async function load() {
  try {
    d.value = await api.get('settings/')
    const v = d.value.values
    access.port = d.value.access.port
    access.address = ['127.0.0.1', 'localhost'].includes(d.value.access.host) ? '' : d.value.access.host
    account.username = d.value.account.username
    Object.assign(defaults, pick(v, ['default_login', 'default_days', 'default_gb', 'default_devices', 'days_presets', 'gb_presets',
      'username_prefix', 'username_digits', 'first_use_default', 'numeric_passwords', 'password_length']))
    Object.assign(msg, pick(v, ['message_android', 'message_guide', 'message_iphone', 'message_status', 'message_language', 'profile_password']))
    Object.assign(setupConf, pick(v, ['setup_ios', 'setup_android', 'brand_name', 'brand_with_username']))
    Object.assign(rate, pick(v, ['ike_limit_enabled', 'ike_limit_rate', 'ike_limit_burst']))
    Object.assign(display, pick(v, ['time_zone', 'jalali', 'public_url']))
  } catch (e) { fail(e) }
}
function st(section, field) {
  const e = errors.value[section]?.[field]
  return e ? { validateStatus: 'error', help: e.join(' ') } : {}
}
async function save(section, body) {
  busy.value = section
  errors.value = { ...errors.value, [section]: {} }
  try {
    const res = await api.post(`settings/${section}/`, { ...body })
    message.success(res.message)
    if (section === 'account') Object.assign(account, { current_password: '', new_password: '', new_password2: '' })
    await Promise.all([load(), session.loadMeta()])
  } catch (e) {
    if (e.status === 400) { errors.value = { ...errors.value, [section]: e.errors }; message.error(e.message) } else fail(e)
  } finally { busy.value = '' }
}
async function saveAccess() {
  const ok = await confirm({ title: t('settings.access_q'), content: t('settings.access_confirm', { url: newUrl.value }) })
  if (ok) await save('access', access)
}
onMounted(load)
</script>

<style scoped>
.settings-grid { display: grid; gap: 16px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 440px), 1fr)); align-items: start; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.three { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.full { width: 100%; }
.sub { margin: 4px 0 8px; font-size: 13px; color: var(--muted); font-weight: 600; }
.newurl { font-weight: 600; padding: 6px 10px; background: var(--soft); border: 1px dashed var(--line); border-radius: 8px; margin: 4px 0 8px; overflow-wrap: anywhere; }
</style>
