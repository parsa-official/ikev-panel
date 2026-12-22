// Numbers, sizes and dates for display. Persian digits only in display numbers in Persian; usernames, passwords,
// IPs and keys are never passed through here (they stay LTR with Western digits).
import dayjs from 'dayjs'
import jalaliday from 'jalaliday'
import { i18n } from '@/i18n'
import { useSession } from '@/stores/session'

dayjs.extend(jalaliday)

const FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹'
const lang = () => i18n.global.locale.value
export const toFaDigits = (s) => String(s).replace(/[0-9]/g, (d) => FA_DIGITS[d]).replace(/\./g, '٫')
export const localDigits = (s) => (lang() === 'fa' ? toFaDigits(s) : String(s))

export function num(n, digits = 0) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return '–'
  const v = Number(n)
  const s = v.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: 0 })
  return lang() === 'fa' ? toFaDigits(s).replace(/,/g, '٬') : s
}

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB']
export function size(bytes) {
  if (bytes === null || bytes === undefined) return '–'
  let v = Number(bytes)
  let i = 0
  while (v >= 1024 && i < UNITS.length - 1) { v /= 1024; i++ }
  const d = v >= 100 || i === 0 ? 0 : v >= 10 ? 1 : 2
  const text = `${num(v, d)} ${UNITS[i]}`
  // keep "12 GB" in this order inside Persian text (left-to-right isolate)
  return lang() === 'fa' ? `\u2066${text}\u2069` : text
}
export const speed = (bps) => `${size(bps)}/s`

export function pct(n) { return n === null || n === undefined ? '–' : `${num(n)}%` }

function wallClock(value) {
  // the wall-clock time in the panel's time zone, as a plain dayjs (no tz plugin needed)
  const tz = useSession().meta?.settings?.time_zone
  const d = value instanceof Date ? value : new Date(typeof value === 'number' ? value * 1000 : value)
  if (Number.isNaN(d.getTime())) return null
  let parts
  try {
    parts = new Intl.DateTimeFormat('en-US', { timeZone: tz || undefined, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(d)
  } catch {
    return dayjs(d)
  }
  const p = Object.fromEntries(parts.map((x) => [x.type, x.value]))
  return dayjs(`${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`)
}

function useJalali() {
  return lang() === 'fa' && useSession().meta?.settings?.jalali !== false
}

export function date(value, withTime = false) {
  if (!value) return '–'
  const w = wallClock(value)
  if (!w) return '–'
  const fmt = withTime ? 'YYYY/MM/DD HH:mm' : 'YYYY/MM/DD'
  if (useJalali()) return toFaDigits(w.calendar('jalali').locale('en').format(fmt))
  if (lang() === 'fa') return toFaDigits(w.format(fmt))
  return w.format(withTime ? 'MMM D, YYYY HH:mm' : 'MMM D, YYYY')
}
export const dateTime = (v) => date(v, true)

export function dayLabel(isoDay) {
  // a short label for chart days ("12/03" or Jalali "۰۹/۲۱")
  const d = dayjs(isoDay + 'T12:00:00')
  if (useJalali()) return toFaDigits(d.calendar('jalali').locale('en').format('MM/DD'))
  return localDigits(d.format('MM/DD'))
}

export function ago(value) {
  if (!value) return i18n.global.t('time.never')
  const t = typeof value === 'number' ? value * 1000 : new Date(value).getTime()
  const s = Math.max(0, Math.round((Date.now() - t) / 1000))
  const T = i18n.global.t
  if (s < 60) return T('time.just_now')
  if (s < 3600) return T('time.min_ago', { n: num(Math.floor(s / 60)) })
  if (s < 86400) return T('time.hours_ago', { n: num(Math.floor(s / 3600)) })
  return T('time.days_ago', { n: num(Math.floor(s / 86400)) })
}

export function duration(seconds) {
  const T = i18n.global.t
  const s = Math.max(0, Math.floor(seconds || 0))
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  if (d) return T('time.dur_dh', { d: num(d), h: num(h) })
  if (h) return T('time.dur_hm', { h: num(h), m: num(m) })
  return T('time.dur_m', { m: num(m) })
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    let ok = false
    try { ok = document.execCommand('copy') } catch { ok = false }
    ta.remove()
    return ok
  }
}

// Copies HTML and plain text together (the paste target picks the richest it understands). Returns true when done.
export async function copyRich(html, plain) {
  try {
    if (window.ClipboardItem && navigator.clipboard?.write) {
      await navigator.clipboard.write([new window.ClipboardItem({
        'text/html': new Blob([html], { type: 'text/html' }),
        'text/plain': new Blob([plain], { type: 'text/plain' }),
      })])
      return true
    }
  } catch { /* fall through to the copy event */ }
  // fallback: a copy event that sets both types (older Firefox, some in-app browsers)
  let done = false
  const onCopy = (e) => {
    e.clipboardData.setData('text/html', html)
    e.clipboardData.setData('text/plain', plain)
    e.preventDefault()
    done = true
  }
  document.addEventListener('copy', onCopy)
  try { document.execCommand('copy') } catch { done = false }
  document.removeEventListener('copy', onCopy)
  return done || copyText(plain)
}
