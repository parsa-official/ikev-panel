<template>
  <a-dropdown :trigger="['click']" placement="bottomRight">
    <a-button size="small" :aria-label="t('users.more_actions', { name: user.username })" data-test="row-menu"><EllipsisOutlined /></a-button>
    <template #overlay>
      <a-menu @click="onClick">
        <a-menu-item key="share" data-test="menu-share"><ShareIcon /> {{ t('users.share') }}</a-menu-item>
        <a-menu-divider />
        <a-menu-item key="extend30"><CalendarOutlined /> {{ t('actions.extend30') }}</a-menu-item>
        <a-menu-item key="extend"><CalendarOutlined /> {{ t('actions.extend') }}</a-menu-item>
        <a-menu-item key="traffic10" :disabled="user.traffic_limit === null"><CloudUploadOutlined /> {{ t('actions.add_gb', { n: num(10) }) }}</a-menu-item>
        <a-menu-item key="traffic" :disabled="user.traffic_limit === null"><CloudUploadOutlined /> {{ t('actions.add_traffic') }}</a-menu-item>
        <a-menu-item key="reset"><ReloadOutlined /> {{ t('actions.reset_usage') }}</a-menu-item>
        <a-menu-item key="toggle"><PoweroffOutlined /> {{ user.status === 'disabled' ? t('actions.enable') : t('actions.disable') }}</a-menu-item>
        <a-menu-item v-if="certOn && !user.has_cert" key="add_cert" data-test="menu-add-cert"><PlatformIcon name="android" /> {{ t('actions.add_cert') }}</a-menu-item>
        <a-menu-item v-if="!user.short_link" key="shorten"><ScissorOutlined /> {{ t('actions.shorten') }}</a-menu-item>
        <a-menu-item key="open"><EditOutlined /> {{ t('actions.edit') }}</a-menu-item>
        <a-menu-divider />
        <a-menu-item key="delete" danger><DeleteOutlined /> {{ t('common.delete') }}</a-menu-item>
      </a-menu>
    </template>
  </a-dropdown>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import {
  CalendarOutlined, CloudUploadOutlined, DeleteOutlined, EditOutlined, EllipsisOutlined, PoweroffOutlined, ReloadOutlined, ScissorOutlined,
} from '@ant-design/icons-vue'
import { computed } from 'vue'
import PlatformIcon from '@/components/PlatformIcon.vue'
import ShareIcon from '@/components/ShareIcon.vue'
import { useUi } from '@/stores/ui'
import { useSession } from '@/stores/session'
import { num } from '@/utils/format'

const props = defineProps({ user: { type: Object, required: true }, actions: { type: Object, required: true } })
const { t } = useI18n()
const router = useRouter()
const session = useSession()
const ui = useUi()
const certOn = computed(() => (session.meta?.create_methods || []).includes('cert'))
function onClick({ key }) {
  const a = props.actions
  const u = props.user
  if (key === 'share') ui.openDelivery(u.id)
  else if (key === 'extend30') a.act(u, 'extend', { days: 30 })
  else if (key === 'extend') a.askAmount('extend', u)
  else if (key === 'traffic10') a.act(u, 'traffic', { gb: 10 })
  else if (key === 'traffic') a.askAmount('traffic', u)
  else if (key === 'reset') a.resetUsage(u)
  else if (key === 'toggle') a.toggle(u)
  else if (key === 'shorten') a.shorten(u)
  else if (key === 'add_cert') a.addCert(u)
  else if (key === 'open') router.push({ name: 'user', params: { id: u.id } })
  else if (key === 'delete') a.remove(u)
}
</script>
