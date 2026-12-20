<template>
  <div class="delivery" data-test="delivery">
    <div class="d-head row wrap">
      <b class="ltr uname">{{ d.user.username }}</b>
      <LoginIcons :user="d.user" />
      <StatusTag :status="d.user.status" :label="d.user.status_label" />
    </div>
    <a-alert v-if="d.user.status !== 'active'" type="warning" show-icon class="mb" :message="t('delivery.not_active', { s: d.user.status_label })" />
    <a-alert v-if="changedTab" type="warning" show-icon class="mb" :message="t('delivery.android_changed')" />

    <a-tabs v-model:active-key="tab" size="small" class="dtabs">
      <a-tab-pane v-for="tb in d.tabs" :key="tb.key" :tab="tb.icon + ' ' + tb.short">
        <p v-if="tb.pending" class="muted">⏳ {{ tb.pending_text }}</p>
        <template v-else>
          <div v-if="tb.profile" class="onetap">
            <a :href="tb.profile.url" class="ant-btn ant-btn-primary dl-btn" data-test="iphone-profile"><DownloadOutlined /> {{ t('delivery.iphone_profile') }}</a>
            <a-button size="small" @click="copy(tb.profile.public_url, t('delivery.link'))"><LinkOutlined /> {{ t('delivery.copy_install_link') }}</a-button>
          </div>
          <CopyField v-for="f in tb.fields" :key="f.label" :label="f.label" :value="f.value" :secret="!!f.secret" />
          <div v-if="tb.files.length || tb.sswan" class="files row wrap">
            <a v-for="f in tb.files" :key="f.name" :href="f.url" class="ant-btn" :class="{ 'ant-btn-primary': f.primary }"><DownloadOutlined /> <span class="ltr">{{ f.name }}</span></a>
            <a v-if="tb.sswan" :href="tb.sswan.url" class="ant-btn"><DownloadOutlined /> {{ t('delivery.sswan') }}</a>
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

    <div class="msg">
      <div class="row"><span class="section-title grow">{{ t('delivery.message') }}</span>
        <a-button type="primary" data-test="copy-message" @click="copy(d.message, t('delivery.message'))"><CopyOutlined /> {{ t('delivery.copy_message') }}</a-button>
      </div>
      <pre class="msg-preview" dir="auto" data-test="message-preview">{{ d.message }}</pre>
    </div>

    <div class="link-box">
      <div class="qr" v-html="d.qr"></div>
      <div class="grow">
        <div class="section-title">{{ t('delivery.status_link') }}</div>
        <a-input :value="d.link" readonly class="ltr" @focus="$event.target.select()">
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
import CopyField from '@/components/CopyField.vue'
import LoginIcons from '@/components/LoginIcons.vue'
import StatusTag from '@/components/StatusTag.vue'
import { useFeedback } from '@/composables'

const props = defineProps({ d: { type: Object, required: true } })
const { t } = useI18n()
const { copy } = useFeedback()
const tab = ref(props.d.tabs[0]?.key)
watch(() => props.d.tabs.map((x) => x.key).join(), () => {
  if (!props.d.tabs.find((x) => x.key === tab.value)) tab.value = props.d.tabs[0]?.key
})
const changedTab = computed(() => props.d.tabs.some((x) => x.changed))
</script>

<style scoped>
.d-head { margin-bottom: 12px; gap: 8px; }
.uname { font-size: 17px; }
.onetap { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
.files { margin-top: 10px; gap: 8px; }
.dl-btn, .files a { display: inline-flex; align-items: center; gap: 6px; }
.guides { margin-top: 6px; }
.guide h4 { margin: 4px 0; font-size: 13px; }
.guide ol { margin: 0 0 8px; padding-inline-start: 20px; font-size: 13px; line-height: 1.65; }
.msg { margin-top: 14px; }
.msg .section-title { margin: 0; }
.msg pre { margin-top: 8px; }
.link-box { display: flex; gap: 16px; align-items: flex-start; margin-top: 16px; }
.qr { flex: none; background: #fff; border-radius: 10px; padding: 4px; border: 1px solid var(--line); }
.qr :deep(svg) { width: 132px; height: 132px; display: block; }
@media (max-width: 520px) { .link-box { flex-direction: column; align-items: center; } .link-box .grow { width: 100%; } }
</style>
