// JSON API client: the session cookie + Django's CSRF token (from its cookie). No token is ever stored by the app.
import { apiBase } from './panel'

export class ApiError extends Error {
  constructor(status, body) {
    super((body && body.detail) || `HTTP ${status}`)
    this.status = status
    this.body = body || {}
    this.errors = (body && body.errors) || {}
    this.code = body && body.code
  }
}

let onUnauthorized = () => {}
export function setUnauthorizedHandler(fn) { onUnauthorized = fn }

function csrfToken() {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)
  return m ? decodeURIComponent(m[1]) : ''
}

export async function request(method, path, body, { query, silent401 = false } = {}) {
  let url = apiBase + path
  if (query) {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== '') qs.set(k, v)
    const s = qs.toString()
    if (s) url += '?' + s
  }
  const headers = { Accept: 'application/json' }
  const init = { method, headers, credentials: 'same-origin' }
  if (method !== 'GET') {
    headers['Content-Type'] = 'application/json'
    headers['X-CSRFToken'] = csrfToken()
    init.body = JSON.stringify(body || {})
  }
  let res
  try {
    res = await fetch(url, init)
  } catch {
    throw new ApiError(0, { detail: 'network' })
  }
  let data = null
  const text = await res.text()
  try { data = text ? JSON.parse(text) : null } catch { data = { detail: text.slice(0, 200) } }
  if (res.status === 401 && !silent401) onUnauthorized()
  if (!res.ok) throw new ApiError(res.status, data)
  return data
}

// multipart upload (FormData); the CSRF header as for JSON
export async function upload(path, form) {
  let res
  try {
    res = await fetch(apiBase + path, { method: 'POST', body: form, credentials: 'same-origin', headers: { 'X-CSRFToken': csrfToken(), Accept: 'application/json' } })
  } catch {
    throw new ApiError(0, { detail: 'network' })
  }
  let data = null
  try { data = await res.json() } catch { data = null }
  if (res.status === 401) onUnauthorized()
  if (!res.ok) throw new ApiError(res.status, data)
  return data
}

// the same with upload progress (big files: the strongSwan APK); onProgress gets 0..1
export function uploadWithProgress(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', apiBase + path)
    xhr.withCredentials = true
    xhr.setRequestHeader('X-CSRFToken', csrfToken())
    xhr.setRequestHeader('Accept', 'application/json')
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total) }
    xhr.onerror = () => reject(new ApiError(0, { detail: 'network' }))
    xhr.onload = () => {
      let data = null
      try { data = JSON.parse(xhr.responseText) } catch { data = null }
      if (xhr.status === 401) onUnauthorized()
      if (xhr.status < 200 || xhr.status >= 300) reject(new ApiError(xhr.status, data))
      else resolve(data)
    }
    xhr.send(form)
  })
}

export const api = {
  get: (path, query, opts) => request('GET', path, null, { ...opts, query }),
  post: (path, body, opts) => request('POST', path, body, opts),
  put: (path, body, opts) => request('PUT', path, body, opts),
  del: (path, opts) => request('DELETE', path, null, opts),
  patch: (path, body, opts) => request('PATCH', path, body, opts),
}
