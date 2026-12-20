import { onBeforeUnmount, onMounted, ref } from 'vue'
import { App } from 'ant-design-vue'
import { useI18n } from 'vue-i18n'
import { copyText } from '@/utils/format'

// true below 768px (phones): bottom tab bar, cards instead of tables, bottom sheets
export function useIsMobile(width = 768) {
  const mq = window.matchMedia(`(max-width: ${width - 1}px)`)
  const isMobile = ref(mq.matches)
  const on = (e) => { isMobile.value = e.matches }
  onMounted(() => mq.addEventListener('change', on))
  onBeforeUnmount(() => mq.removeEventListener('change', on))
  return isMobile
}

// Runs fn every `ms` while the tab is visible (and once when it becomes visible again).
export function usePolling(fn, ms) {
  let timer = null
  let busy = false
  const tick = async () => {
    if (busy || document.hidden) return
    busy = true
    try { await fn() } catch { /* shown by the page */ } finally { busy = false }
  }
  const start = () => { stop(); timer = setInterval(tick, ms) }
  const stop = () => { if (timer) clearInterval(timer); timer = null }
  const onVis = () => { if (!document.hidden) tick() }
  onMounted(() => { start(); document.addEventListener('visibilitychange', onVis) })
  onBeforeUnmount(() => { stop(); document.removeEventListener('visibilitychange', onVis) })
  return { tick, start, stop }
}

// toasts + confirm dialogs that follow the theme and direction (Ant's App context)
export function useFeedback() {
  const { message, modal } = App.useApp()
  const { t } = useI18n()
  const fail = (err) => {
    const text = err?.status === 0 ? t('common.network_error') : (err?.message || t('common.error'))
    message.error(text)
  }
  const confirm = (opts) => new Promise((resolve) => {
    modal.confirm({
      okText: t('common.ok'), cancelText: t('common.cancel'), centered: true, ...opts,
      onOk: () => resolve(true), onCancel: () => resolve(false),
    })
  })
  const copy = async (text, what) => {
    if (await copyText(text)) message.success(what ? t('common.copied_x', { x: what }) : t('common.copied'))
    else message.error(t('common.copy_failed'))
  }
  return { message, modal, fail, confirm, copy }
}
