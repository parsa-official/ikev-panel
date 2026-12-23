<template>
  <span class="logins">
    <a-tooltip v-if="user.has_eap" :title="t('login.eap')"><span class="li eap" :aria-label="t('login.eap')"><LockOutlined /></span></a-tooltip>
    <a-tooltip v-if="user.has_cert" :title="t('login.cert')"><span class="li cert" :class="{ pending: user.cert_pending }" :aria-label="t('login.cert')"><PlatformIcon name="android" /></span></a-tooltip>
    <a-tooltip v-if="!user.in_sync && user.status === 'active'" :title="t('users.syncing')"><span class="li sync"><SyncOutlined spin /></span></a-tooltip>
  </span>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import { LockOutlined, SyncOutlined } from '@ant-design/icons-vue'
import PlatformIcon from '@/components/PlatformIcon.vue'
defineProps({ user: { type: Object, required: true } })
const { t } = useI18n()
</script>
<style scoped>
.logins { display: inline-flex; gap: 4px; vertical-align: middle; }
.li { width: 20px; height: 20px; border-radius: 6px; display: inline-grid; place-items: center; font-size: 12px; }
.eap { background: color-mix(in srgb, #2563eb 14%, transparent); color: #2563eb; }
.cert { background: color-mix(in srgb, #16a34a 14%, transparent); color: #16a34a; }
.cert.pending { opacity: .5; }
.sync { color: var(--muted); }
</style>
