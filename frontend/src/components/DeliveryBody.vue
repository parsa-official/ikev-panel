<template>
  <div class="delivery" data-test="delivery">
    <div class="d-head row wrap">
      <b class="ltr uname">{{ d.user.username }}</b>
      <LoginIcons :user="d.user" />
      <StatusTag :status="d.user.status" :label="d.user.status_label" />
    </div>
    <a-alert v-if="d.user.status !== 'active'" type="warning" show-icon class="mb" :message="t('delivery.not_active', { s: d.user.status_label })" />
    <a-alert v-if="changedTab" type="warning" show-icon class="mb" :message="t('delivery.android_changed')" />
    <a-alert v-if="d.android_hint" type="info" show-icon class="mb" data-test="android-hint" :message="t('delivery.android_hint')">
      <template #action>
        <a-button size="small" :loading="actions.busy.value" data-test="add-cert" @click="addCert">{{ t('actions.add_cert') }}</a-button>
      </template>
    </a-alert>

    <a-tabs v-model:active-key="tab" size="small" class="dtabs">
      <a-tab-pane v-for="tb in d.tabs" :key="tb.key">
        <template #tab><PlatformIcon :name="tb.key" /> {{ tb.short }}</template>
        <p v-if="tb.pending" class="muted">⏳ {{ tb.pending_text }}</p>
        <template v-else>
          <div v-if="tb.profile" class="onetap">
            <a-button type="primary" :href="tb.profile.url" class="dl-btn" data-test="iphone-profile"><AppIcon name="profile" :size="18" class="btn-ico" /> {{ t('delivery.iphone_profile') }}</a-button>
            <a-button size="small" @click="copy(tb.profile.public_url, t('delivery.link'))"><LinkOutlined /> {{ t('delivery.copy_install_link') }}</a-button>
          </div>
          <CopyField v-for="f in tb.fields" :key="f.label" :label="f.label" :value="f.value" :secret="!!f.secret" />
          <div v-if="tb.files.length || tb.sswan" class="files row wrap">
            <a-button v-for="f in tb.files" :key="f.name" :href="f.url" :type="f.primary ? 'primary' : 'default'"><DownloadOutlined /> <span class="ltr">{{ f.name }}</span></a-button>
            <a-button v-if="tb.sswan" :href="tb.sswan.url" data-test="sswan"><AppIcon name="strongswan" :size="18" class="btn-ico" /> {{ t('delivery.sswan') }}</a-button>
          </div>
          <a-collapse v-if="tb.sections.length" ghost size="small" class="guides">
            <a-collapse-panel key="g" :header="t('delivery.guide')">
              <div v-if="tb.profile_steps && tb.profile" class="guide">
                <h4>{{ t('delivery.one_tap') }}</h4>
                <ol><li v-for="(s, i) in tb.profile_steps" :key="i">{{ s }}</li></ol>
              </div>
              <div v-for="(sec, i) in tb.sections" :key="i" class="guide">
                <h4 v-if="sec.title">{{ sec.title }}</h4>
                <ol><li v-for="(s, j) in sec.items" :key="j">{{ s }}</li></ol>
              </div>
              <p class="muted small">{{ d.brand_note }}</p>
            </a-collapse-panel>
          </a-collapse>
        </template>
      </a-tab-pane>
    </a-tabs>

    <MessageBox v-if="d.messages" :key="d.user.id" :messages="d.messages" :default-language="d.message_language" :setting="d.message_language_setting" @lang="msgLang = $event" />
    <!-- phones: the system share sheet (Telegram, WhatsApp...) with the message and the QR code; hidden where it does not exist -->
    <a-button v-if="canShare && d.messages" type="primary" block class="mb" data-test="share-sheet" @click="shareSheet"><ShareIcon /> {{ t('delivery.share_sheet') }}</a-button>

    <div class="link-box" data-test="setup-box">
      <div class="qr-col">
        <div class="qr" v-html="d.setup_qr"></div>
        <a-button size="small" :href="d.setup_qr_png" data-test="qr-png"><DownloadOutlined /> {{ t('delivery.qr_png') }}</a-button>
      </div>
      <div class="grow">
        <div class="section-title">📲 {{ t('delivery.setup_link') }}</div>
        <a-input :value="d.setup_link" readonly class="ltr" data-test="setup-link" @focus="$event.target.select()">
          <template #suffix><a-button size="small" type="text" :aria-label="t('delivery.copy_link')" @click="copy(d.setup_link, t('delivery.setup_link'))"><CopyOutlined /></a-button></template>
        </a-input>
        <p class="muted small mt-s">{{ t('delivery.setup_help') }}</p>
        <div class="section-title sm">{{ t('delivery.status_link') }}</div>
        <a-input :value="d.link" readonly size="small" class="ltr" @focus="$event.target.select()">
          <template #suffix><a-button size="small" type="text" :aria-label="t('delivery.copy_link')" @click="copy(d.link, t('delivery.link'))"><CopyOutlined /></a-button></template>
        </a-input>
        <p class="muted small mt-s">{{ t('delivery.link_warning') }}</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { CopyOutlined, DownloadOutlined, LinkOutlined } from '@ant-design/icons-vue'
import AppIcon from '@/components/AppIcon.vue'
import PlatformIcon from '@/components/PlatformIcon.vue'
import ShareIcon from '@/components/ShareIcon.vue'
import CopyField from '@/components/CopyField.vue'
import LoginIcons from '@/components/LoginIcons.vue'
import MessageBox from '@/components/MessageBox.vue'
import StatusTag from '@/components/StatusTag.vue'
import { useFeedback } from '@/composables'
import { useUserActions } from '@/userActions'

const props = defineProps({ d: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const { t } = useI18n()
const { copy } = useFeedback()
// «Add Android file login» from the hint: the card reloads and waits for the worker to make the file
const actions = useUserActions((res) => { if (res) emit('changed') })
// «Share…»: navigator.share with the Telegram-format message in the chosen language, plus the QR code as a PNG when the
// browser can share files. The PNG is fetched in advance: the share sheet must open right after the tap.
const canShare = typeof navigator !== 'undefined' && typeof navigator.share === 'function'
const msgLang = ref(props.d.message_language)
let qrFile = null
if (canShare && props.d.setup_qr_png) {
  fetch(props.d.setup_qr_png, { credentials: 'same-origin' }).then((r) => (r.ok ? r.blob() : null)).then((b) => {
    if (!b) return
    const f = new File([b], `setup-${props.d.user.username}.png`, { type: 'image/png' })
    if (navigator.canShare?.({ files: [f] })) qrFile = f
  }).catch(() => {})
}
async function shareSheet() {
  const text = (props.d.messages[msgLang.value] || props.d.messages.en).telegram
  const data = qrFile ? { text, files: [qrFile] } : { text }
  try {
    await navigator.share(data)
  } catch (e) {
    if (e?.name === 'AbortError') return  // closed without sharing
    if (qrFile) { try { await navigator.share({ text }); return } catch { /* fall through */ } }
    copy(text, t('delivery.message'))
  }
}
function addCert() { actions.addCert(props.d.user) }
const tab = ref(props.d.tabs[0]?.key)
watch(() => props.d.tabs.map((x) => x.key).join(), () => {
  if (!props.d.tabs.find((x) => x.key === tab.value)) tab.value = props.d.tabs[0]?.key
})
const changedTab = computed(() => props.d.tabs.some((x) => x.changed))
</script>

<style scoped>
.btn-ico { margin-inline-end: 6px; vertical-align: -4px; }
.d-head { margin-bottom: 12px; gap: 8px; }
.uname { font-size: 17px; }
.onetap { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
.files { margin-top: 10px; gap: 8px; }
.dl-btn, .files a { display: inline-flex; align-items: center; gap: 6px; }
.guides { margin-top: 6px; }
.guide h4 { margin: 4px 0; font-size: 13px; }
.guide ol { margin: 0 0 8px; padding-inline-start: 20px; font-size: 13px; line-height: 1.65; }
.link-box { display: flex; gap: 16px; align-items: flex-start; margin-top: 16px; }
.qr-col { flex: none; display: flex; flex-direction: column; align-items: center; gap: 8px; }
.qr { background: #fff; border-radius: 10px; padding: 4px; border: 1px solid var(--line); }
.section-title.sm { font-size: 13px; margin-top: 12px; }
.qr :deep(svg) { width: 132px; height: 132px; display: block; }
@media (max-width: 520px) { .link-box { flex-direction: column; align-items: center; } .link-box .grow { width: 100%; } }
</style>
