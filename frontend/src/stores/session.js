import { defineStore } from 'pinia'
import { api } from '@/api'
import { i18n, applyDocumentLanguage } from '@/i18n'
import { PANEL } from '@/panel'

const THEME_KEY = 'ikev-theme'

function systemTheme() {
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function savedTheme() {
  try {
    const t = localStorage.getItem(THEME_KEY)
    return t === 'dark' || t === 'light' ? t : null
  } catch {
    return null
  }
}

export const useSession = defineStore('session', {
  state: () => ({
    checked: false,
    authenticated: false,
    username: '',
    language: PANEL.language,
    theme: savedTheme() || systemTheme(),
    themeChosen: !!savedTheme(),
    meta: null,
    version: PANEL.version,
  }),
  getters: {
    server: (s) => s.meta?.server || {},
    settings: (s) => s.meta?.settings || {},
    isFa: (s) => s.language === 'fa',
  },
  actions: {
    async check() {
      const data = await api.get('session/', null, { silent401: true })
      this.authenticated = data.authenticated
      this.username = data.username
      this.setLanguageLocal(data.language)
      this.checked = true
      return data
    },
    async loadMeta() {
      this.meta = await api.get('meta/')
      this.username = this.meta.username
      return this.meta
    },
    async login(username, password) {
      const data = await api.post('login/', { username, password }, { silent401: true })
      this.authenticated = true
      this.username = data.username
      this.setLanguageLocal(data.language)
      await this.loadMeta()
    },
    async logout() {
      try { await api.post('logout/') } finally {
        this.authenticated = false
        this.meta = null
      }
    },
    setLanguageLocal(lang) {
      const l = lang === 'fa' ? 'fa' : 'en'
      this.language = l
      i18n.global.locale.value = l
      applyDocumentLanguage(l)
    },
    async setLanguage(lang) {
      await api.post('language/', { language: lang }, { silent401: true })
      this.setLanguageLocal(lang)
      if (this.authenticated) await this.loadMeta() // server texts (filters, hints) follow the language
    },
    setTheme(theme) {
      this.theme = theme
      this.themeChosen = true
      try { localStorage.setItem(THEME_KEY, theme) } catch { /* private mode */ }
      document.documentElement.setAttribute('data-theme', theme)
    },
    followSystemTheme() {
      if (!window.matchMedia) return
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (e) => {
        if (!this.themeChosen) {
          this.theme = e.matches ? 'dark' : 'light'
          document.documentElement.setAttribute('data-theme', this.theme)
        }
      })
    },
  },
})
