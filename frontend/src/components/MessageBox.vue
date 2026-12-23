<template>
  <div class="msgbox" data-test="message-box">
    <div class="mb-head">
      <span class="section-title">{{ t('delivery.message') }}</span>
      <div class="grow"></div>
      <!-- the language of the MESSAGE only (not of the panel) -->
      <a-radio-group v-model:value="lang" size="small" button-style="solid" :aria-label="t('message.language')" data-test="message-lang">
        <a-radio-button value="en">EN</a-radio-button>
        <a-radio-button value="fa">فا</a-radio-button>
      </a-radio-group>
    </div>
    <a-segmented v-model:value="view" :options="viewOptions" block size="small" class="mb-view" data-test="message-view" />
    <div v-if="view === 'html'" class="msg-preview html-preview" :dir="current.structure.dir" data-test="message-preview" v-html="current.html"></div>
    <pre v-else class="msg-preview" :dir="current.structure.dir" data-test="message-preview">{{ current[view] }}</pre>
    <div class="mb-buttons">
      <a-button type="primary" data-test="copy-telegram" @click="copyTelegram"><PlatformIcon name="telegram" /> {{ t('message.copy_telegram') }}</a-button>
      <a-button data-test="copy-plain" @click="copyPlain"><CopyOutlined /> {{ t('message.copy_plain') }}</a-button>
      <a-tooltip :title="t('message.html_tip')">
        <a-button data-test="copy-html" @click="copyHtml"><LinkOutlined /> {{ t('message.copy_html') }} <a-tag class="exp" color="orange">{{ t('message.experimental') }}</a-tag></a-button>
      </a-tooltip>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { CopyOutlined, LinkOutlined } from '@ant-design/icons-vue'
import PlatformIcon from '@/components/PlatformIcon.vue'
import { useFeedback } from '@/composables'
import { useSession } from '@/stores/session'
import { copyRich } from '@/utils/format'

const emit = defineEmits(['lang'])
const props = defineProps({
  messages: { type: Object, required: true }, // {en: {telegram, plain, html, structure}, fa: {...}}
  defaultLanguage: { type: String, default: 'fa' },
  setting: { type: String, default: 'fa' }, // en | fa | panel
})
const { t } = useI18n()
const session = useSession()
const { message, copy } = useFeedback()

// the last language chosen in a card, per admin; only reused while the setting is the same
const KEY = () => `ikev-msg-lang:${session.username || 'admin'}`
function remembered() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY()) || 'null')
    return v && v.setting === props.setting && ['en', 'fa'].includes(v.lang) ? v.lang : null
  } catch {
    return null
  }
}
function initial() {
  if (props.setting === 'panel') return remembered() || session.language
  return remembered() || props.defaultLanguage
}
const lang = ref(initial())
watch(lang, (v) => emit('lang', v), { immediate: true })  // the Share… button sends the message in this language
watch(lang, (v) => { try { localStorage.setItem(KEY(), JSON.stringify({ lang: v, setting: props.setting })) } catch { /* private mode */ } })

const view = ref('telegram')
const viewOptions = computed(() => [
  { value: 'telegram', label: t('message.view_telegram') },
  { value: 'plain', label: t('message.view_plain') },
  { value: 'html', label: t('message.view_html') },
])
const current = computed(() => props.messages[lang.value] || props.messages.en)

function copyTelegram() { view.value = 'telegram'; copy(current.value.telegram, t('delivery.message')) }
function copyPlain() { view.value = 'plain'; copy(current.value.plain, t('delivery.message')) }
async function copyHtml() {
  view.value = 'html'
  if (await copyRich(current.value.html, current.value.plain)) message.success(t('message.copied_html'))
  else message.error(t('common.copy_failed'))
}
</script>

<style scoped>
.msgbox { margin-top: 14px; }
.mb-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.mb-head .section-title { margin: 0; }
.mb-view { margin-bottom: 8px; }
.mb-view :deep(.ant-segmented-item-label) { white-space: normal; line-height: 1.3; padding-block: 4px; padding-inline: 4px; }
.html-preview :deep(code) { font-family: var(--mono); background: color-mix(in srgb, var(--brand) 12%, transparent); padding: 0 4px; border-radius: 4px; unicode-bidi: isolate; direction: ltr; }
.html-preview :deep(a) { color: var(--brand); }
.html-preview { white-space: normal; }
.mb-buttons { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.mb-buttons .ant-btn { height: auto; min-height: 32px; white-space: normal; text-align: start; }
.exp { margin-inline-start: 4px; margin-inline-end: 0; font-size: 10.5px; line-height: 16px; padding: 0 5px; }
@media (max-width: 520px) { .mb-buttons { display: grid; grid-template-columns: 1fr; } .mb-buttons .ant-btn { width: 100%; justify-content: center; text-align: center; } }
</style>
