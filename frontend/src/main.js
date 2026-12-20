import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { i18n, applyDocumentLanguage } from './i18n'
import { router } from './router'
import { setUnauthorizedHandler } from './api'
import { useSession } from './stores/session'
import { PANEL } from './panel'
import './assets/main.css'

const app = createApp(App)
app.use(createPinia())
app.use(i18n)
app.use(router)

const session = useSession()
applyDocumentLanguage(session.language)
document.documentElement.setAttribute('data-theme', session.theme)
session.followSystemTheme()

setUnauthorizedHandler(() => {
  session.authenticated = false
  session.meta = null
  const current = router.currentRoute.value
  if (current.name !== 'login') router.replace({ name: 'login', query: { next: current.fullPath } })
})

app.mount('#app')

// static files only (see vite.config.js); the worker lives at the admin root
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register(PANEL.basePath + 'sw.js', { scope: PANEL.basePath }).catch(() => {})
  })
}
