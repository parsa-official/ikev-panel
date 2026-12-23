// One place for the actions on users (single and many), with confirmations and toasts.
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '@/api'
import { useFeedback } from '@/composables'
import { useUi } from '@/stores/ui'

export function useUserActions(after = () => {}) {
  const { t } = useI18n()
  const ui = useUi()
  const { message, fail, confirm } = useFeedback()
  const busy = ref(false)
  // the amount dialog (extend / add traffic) shared by single and bulk actions
  const amount = ref({ open: false, kind: 'extend', target: null })

  async function run(fn) {
    busy.value = true
    try {
      const res = await fn()
      if (res?.message) message.success(res.message)
      ui.usersChanged()
      await after(res)
      return res
    } catch (e) {
      fail(e)
      return null
    } finally {
      busy.value = false
    }
  }

  const act = (user, action, extra = {}) => run(() => api.post(`users/${user.id}/action/`, { action, ...extra }))
  const bulk = (ids, action, extra = {}) => run(() => api.post('users/bulk-action/', { ids, action, ...extra }))

  async function remove(user) {
    const ok = await confirm({ title: t('users.delete_q', { name: user.username }), content: t('users.delete_text'), okType: 'danger', okText: t('common.delete') })
    if (ok) return run(() => api.del(`users/${user.id}/`))
    return null
  }
  async function removeMany(ids) {
    const ok = await confirm({ title: t('users.delete_many_q', { n: ids.length }), content: t('users.delete_text'), okType: 'danger', okText: t('common.delete') })
    if (ok) return bulk(ids, 'delete')
    return null
  }
  async function toggle(user) {
    if (user.status === 'disabled') return act(user, 'enable')
    const ok = await confirm({ title: t('users.disable_q', { name: user.username }), content: t('users.disable_text') })
    return ok ? act(user, 'disable') : null
  }
  async function shorten(user) {
    const ok = await confirm({ title: t('users.shorten_q', { name: user.username }), content: t('users.shorten_text'), okType: 'danger', okText: t('actions.shorten') })
    return ok ? act(user, 'shorten_link') : null
  }
  async function shortenMany(ids) {
    const ok = await confirm({ title: t('users.shorten_many_q', { n: ids.length }), content: t('users.shorten_text'), okType: 'danger', okText: t('actions.shorten') })
    return ok ? bulk(ids, 'shorten_link') : null
  }
  async function addCert(user) {
    const ok = await confirm({ title: t('users.add_cert_q', { name: user.username }), content: t('users.add_cert_text'), okText: t('actions.add_cert') })
    return ok ? act(user, 'add_cert') : null
  }
  async function addCertMany(ids) {
    const ok = await confirm({ title: t('users.add_cert_many_q', { n: ids.length }), content: t('users.add_cert_text'), okText: t('actions.add_cert') })
    return ok ? bulk(ids, 'add_cert') : null
  }
  async function resetUsage(user) {
    const ok = await confirm({ title: t('users.reset_q', { name: user.username }) })
    return ok ? act(user, 'reset_usage') : null
  }
  function askAmount(kind, target) { amount.value = { open: true, kind, target } }
  function onAmount(value) {
    const { kind, target } = amount.value
    const extra = kind === 'extend' ? { days: value } : { gb: value }
    const action = kind === 'extend' ? 'extend' : 'traffic'
    if (Array.isArray(target)) return bulk(target, action, extra)
    return act(target, action, extra)
  }
  return { busy, act, bulk, remove, removeMany, toggle, resetUsage, shorten, shortenMany, addCert, addCertMany, amount, askAmount, onAmount }
}
