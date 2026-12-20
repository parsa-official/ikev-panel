import { createI18n } from 'vue-i18n'
import en from './en'
import fa from './fa'
import { PANEL } from '@/panel'

export const i18n = createI18n({
  legacy: false,
  locale: PANEL.language,
  fallbackLocale: 'en',
  messages: { en, fa },
  missingWarn: false,
  fallbackWarn: false,
})

export function applyDocumentLanguage(lang) {
  const html = document.documentElement
  html.setAttribute('lang', lang)
  html.setAttribute('dir', lang === 'fa' ? 'rtl' : 'ltr')
}
