// What Django told the page (vpn/templates/vpn/spa.html): where the admin area lives, its language, the version.
const raw = window.__PANEL__ || {}
export const PANEL = {
  basePath: raw.basePath || '/',
  language: raw.language === 'fa' ? 'fa' : 'en',
  version: raw.version || '',
  legacyPath: raw.legacyPath || '/legacy/',
}
export const apiBase = PANEL.basePath + 'api/'
