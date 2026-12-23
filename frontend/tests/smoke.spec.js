// Log in, create a user of each login type, open the card and copy the message, extend / add traffic / disable /
// delete, bulk create 10, then switch EN/فا and dark/light at 375, 1024 and 1440 px and check nothing scrolls sideways.
import { test, expect } from '@playwright/test'
import { mkdirSync } from 'node:fs'

const ADMIN = { user: 'admin', password: 'e2e-Admin-pass-1' }
const SHOTS = process.env.E2E_SHOTS || 'screenshots'
mkdirSync(SHOTS, { recursive: true })
const RUN = Date.now().toString(36).slice(-4)

async function login(page) {
  await page.goto('/login')
  await page.fill('input[name=username]', ADMIN.user)
  await page.fill('input[name=password]', ADMIN.password)
  await page.click('[data-test=login-submit]')
  await expect(page).toHaveURL(/\/$/)
  await setPrefs(page, 'en', 'light')
}

// the admin's language is saved on the server; the theme in localStorage
async function setPrefs(page, lang, theme) {
  await page.evaluate(async ([l, th]) => {
    localStorage.setItem('ikev-theme', th)
    const token = document.cookie.match(/csrftoken=([^;]+)/)[1]
    await fetch('/api/language/', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token }, body: JSON.stringify({ language: l }) })
  }, [lang, theme])
  await page.reload()
}

async function noSidewaysScroll(page, tag) {
  const r = await page.evaluate(() => {
    const de = document.documentElement
    const wide = [...document.querySelectorAll('body *')].filter((e) => {
      const b = e.getBoundingClientRect()
      return b.width > 0 && (b.right > de.clientWidth + 1 || b.left < -1) && getComputedStyle(e).position !== 'fixed' &&
        !e.closest('.ant-drawer, .ant-modal-wrap, .ant-dropdown, .ant-select-dropdown, .ant-tooltip, .chips-scroll, .ant-message')
    }).slice(0, 3).map((e) => e.tagName + '.' + String(e.className).slice(0, 60))
    return { sw: de.scrollWidth, cw: de.clientWidth, wide }
  })
  expect(r.sw, `${tag}: sideways scroll ${JSON.stringify(r)}`).toBeLessThanOrEqual(r.cw + 1)
}

test('create, deliver, act, bulk', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await login(page)
  await page.goto('/users')

  // one user per login type
  for (const type of ['eap', 'cert', 'both']) {
    await page.click('[data-test=new-user]')
    const drawer = page.locator('.ant-drawer-content')
    await expect(drawer.locator('input[name=username]')).not.toHaveValue('')
    const name = `e2e${type}${RUN}`
    await drawer.locator('input[name=username]').fill(name)
    await drawer.getByRole('button', { name: '10 GB', exact: true }).click()
    await drawer.locator(`.login-types label:has(input[value=${type}])`).click()
    await drawer.locator('[data-test=create-save]').click()
    const card = page.locator('[data-test=delivery]')
    await expect(card).toBeVisible()
    await expect(card.locator('.uname')).toHaveText(name)
    const preview = card.locator('[data-test=message-preview]')
    await card.locator('[data-test=message-lang] label:has(input[value=en])').click()
    await expect(preview).toContainText(`🔐 Account – ${name}`)
    await expect(preview).not.toContainText('Remote ID')
    if (type !== 'cert') await expect(card.locator('[data-test=iphone-profile]')).toBeVisible()
    await card.locator('[data-test=copy-telegram]').click()
    const copied = await page.evaluate(() => navigator.clipboard.readText())
    expect(copied).toContain(`Username: \`${name}\``)
    if (type === 'eap') await page.screenshot({ path: `${SHOTS}/delivery-1280-en.png` })
    await page.keyboard.press('Escape')
    await expect(card).toBeHidden()
  }

  // actions on the eap user from its row menu
  const name = `e2eeap${RUN}`
  await page.fill('.search input', name)
  const row = page.locator('tr', { hasText: name })
  await expect(row).toHaveCount(1)
  await row.locator('[data-test=row-menu]').click()
  await page.locator('.ant-dropdown-menu-item', { hasText: 'Extend 30 days' }).click()
  await expect(page.locator('.ant-message')).toContainText('extended')
  await row.locator('[data-test=row-menu]').click()
  await page.locator('.ant-dropdown-menu-item', { hasText: 'Add traffic' }).click()
  await page.locator('.ant-modal .ant-input-number-input').fill('5')
  await page.locator('.ant-modal-footer .ant-btn-primary').click()
  await expect(page.locator('.ant-message')).toContainText('increased')
  await row.locator('[data-test=row-menu]').click()
  await page.locator('.ant-dropdown-menu-item', { hasText: 'Disable' }).click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-primary').click()
  await expect(row.locator('.online .dot')).toHaveClass(/\bbad\b/)  // red dot and red name, the reason in the tooltip
  await expect(row.locator('.uname')).toHaveAttribute('aria-label', `${name} · Disabled`)
  await row.locator('[data-test=row-menu]').click()
  await page.locator('.ant-dropdown-menu-item-danger').click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-dangerous').click()
  await expect(page.locator('tr', { hasText: name })).toHaveCount(0)

  // bulk create 10
  await page.goto('/bulk')
  await page.fill('input[name=prefix]', `b${RUN}x`)
  await page.locator('[data-test=bulk-save]').click()
  await expect(page).toHaveURL(/\/bulk\/[0-9a-f]{8}$/)
  await expect(page.locator('.ant-table-tbody tr')).toHaveCount(10)
  await page.locator('[data-test=copy-all]').click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(`b${RUN}x01`)
})

for (const [w, h] of [[320, 640], [375, 812], [390, 844], [1024, 768], [1440, 900]]) {
  test(`layout ${w}px in en/fa and light/dark`, async ({ browser }) => {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, isMobile: w < 500, hasTouch: w < 500 })
    const page = await ctx.newPage()
    await login(page)
    for (const lang of ['en', 'fa']) {
      for (const theme of ['light', 'dark']) {
        await setPrefs(page, lang, theme)
        for (const path of ['/', '/users', '/live', '/psk', '/settings', '/bulk']) {
          await page.goto(path)
          await page.waitForLoadState('networkidle')
          const tag = `${path} ${w}px ${lang} ${theme}`
          expect(await page.evaluate(() => [document.documentElement.lang, document.documentElement.dir, document.documentElement.dataset.theme]))
            .toEqual([lang, lang === 'fa' ? 'rtl' : 'ltr', theme])
          await noSidewaysScroll(page, tag)
          expect(await page.evaluate(OVERFLOW_JS, 'main'), tag).toEqual([])
          if (['/', '/users', '/settings'].includes(path)) {
            await page.screenshot({ path: `${SHOTS}/${path === '/' ? 'dashboard' : path.slice(1)}-${w}-${lang}-${theme}.png`, fullPage: true })
          }
        }
        // the card on this size
        await page.goto('/users')
        await page.waitForLoadState('networkidle')
        const cardBtn = page.getByRole('button', { name: lang === 'fa' ? 'اشتراک‌گذاری' : 'Share', exact: true }).first()
        if (await cardBtn.count()) {
          await cardBtn.click()
          await expect(page.locator('[data-test=delivery]')).toBeVisible()
          await page.waitForTimeout(500) // the opening animation
          await page.screenshot({ path: `${SHOTS}/share-${w}-${lang}-${theme}.png` })
          await page.keyboard.press('Escape')
        }
      }
    }
    await ctx.close()
  })
}

// ---------------------------------------------------------------- v2.1: drawer and message box on small phones
const OVERFLOW_JS = (root) => {
  const box = document.querySelector(root)
  if (!box) return ['no ' + root]
  const bad = []
  const r = (e) => e.getBoundingClientRect()
  // text never leaves its own button / segment / tag
  box.querySelectorAll('.ant-radio-button-wrapper, .ant-btn, .ant-tag, .ant-segmented-item, .fchip').forEach((el) => {
    if (!el.offsetParent) return
    const b = r(el)
    el.querySelectorAll('span, label').forEach((c) => {
      const cb = r(c)
      if (cb.width && (cb.left < b.left - 1 || cb.right > b.right + 1 || cb.top < b.top - 1 || cb.bottom > b.bottom + 1)) {
        bad.push(`text outside ${el.className.split(' ')[0]}: "${(c.textContent || '').trim().slice(0, 30)}"`)
      }
    })
  })
  // a control never covers its hint / error / extra text
  box.querySelectorAll('.ant-form-item').forEach((item) => {
    const parts = [...item.querySelectorAll('.ant-form-item-control-input, .hint, .ant-form-item-explain, .ant-form-item-extra')].filter((e) => e.offsetParent)
    for (let i = 0; i < parts.length; i++) {
      for (let j = i + 1; j < parts.length; j++) {
        if (parts[i].contains(parts[j]) || parts[j].contains(parts[i])) continue
        const a = r(parts[i]), b = r(parts[j])
        if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) {
          bad.push(`overlap in "${(item.querySelector('label')?.textContent || '').trim()}": ${parts[i].className} / ${parts[j].className}`)
        }
      }
    }
  })
  // nothing wider than the panel
  const outer = r(box)
  box.querySelectorAll('*').forEach((el) => {
    const b = r(el)
    if (b.width && el.offsetParent && (b.right > outer.right + 1 || b.left < outer.left - 1) && !el.closest('.ant-select-dropdown, .chips-scroll')) {
      // content cut off by an ellipsis / scrolling container that itself fits is fine
      let clipped = false
      for (let p = el.parentElement; p && p !== box.parentElement; p = p.parentElement) {
        const cs = getComputedStyle(p)
        if (cs.overflowX !== 'visible') { const pb = r(p); if (pb.right <= outer.right + 1 && pb.left >= outer.left - 1) { clipped = true; break } }
      }
      if (!clipped) bad.push(`wider than the panel: ${el.tagName}.${String(el.className).slice(0, 40)} "${(el.textContent || '').trim().slice(0, 30)}"`)
    }
  })
  return [...new Set(bad)].slice(0, 8)
}

for (const w of [320, 375, 390]) {
  test(`new user drawer and message box at ${w}px`, async ({ browser }) => {
    const ctx = await browser.newContext({ viewport: { width: w, height: 760 }, isMobile: true, hasTouch: true })
    await ctx.grantPermissions(['clipboard-read', 'clipboard-write'])
    const page = await ctx.newPage()
    await login(page)
    for (const lang of ['en', 'fa']) {
      for (const theme of ['light', 'dark']) {
        await setPrefs(page, lang, theme)
        await page.goto('/users')
        await page.locator('.fab').click()
        const drawer = page.locator('.ant-drawer-content')
        await expect(drawer.locator('input[name=username]')).not.toHaveValue('')
        await page.waitForTimeout(400)
        // defaults: 30 days chip selected, 1 device
        await expect(drawer.getByRole('button', { name: lang === 'fa' ? '۳۰' : '30', exact: true })).toHaveClass(/ant-btn-primary/)
        await expect(drawer.locator('.limits .two input').first()).toHaveValue(lang === 'fa' ? /^(1|۱)$/ : '1')
        // short labels in three equal columns
        const labels = await drawer.locator('.login-types .ant-radio-button-wrapper').allInnerTexts()
        expect(labels.map((x) => x.trim())).toEqual(lang === 'fa' ? ['یوزر و رمز', 'فایل اندروید', 'هر دو'] : ['Password', 'Android file', 'Both'])
        const widths = await drawer.locator('.login-types .ant-radio-button-wrapper').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().width)))
        expect(Math.max(...widths) - Math.min(...widths)).toBeLessThanOrEqual(2)
        expect(await page.evaluate(OVERFLOW_JS, '.ant-drawer-content'), `drawer ${w}px ${lang} ${theme}`).toEqual([])
        if (w === 390) await page.screenshot({ path: `${SHOTS}/drawer-${w}-${lang}-${theme}.png` })

        // create (both logins) and check the message box
        const name = `m${w}${lang}${theme[0]}${RUN}`
        await drawer.locator('input[name=username]').fill(name)
        await drawer.locator('.login-types label:has(input[value=eap])').click()
        await drawer.locator('[data-test=create-save]').click()
        const card = page.locator('[data-test=delivery]')
        await expect(card).toBeVisible()
        await page.waitForTimeout(400)
        expect(await page.evaluate(OVERFLOW_JS, '.ant-drawer-content'), `card ${w}px ${lang} ${theme}`).toEqual([])
        await expect(card.locator('[data-test=setup-box] [data-test=qr-png]')).toBeVisible()
        await expect(card.locator('[data-test=setup-link]')).toHaveValue(/\/i\/[A-Za-z0-9]{10}\?lang=/)
        const preview = card.locator('[data-test=message-preview]')
        // the message language is independent of the panel's
        await card.locator('[data-test=message-lang] label:has(input[value=fa])').click()
        await expect(preview).toContainText(`🔐 اکانت – ${name}`)
        expect(await page.evaluate(() => document.documentElement.lang)).toBe(lang)
        await card.locator('[data-test=message-lang] label:has(input[value=en])').click()
        await expect(preview).toContainText(`🔐 Account – ${name}`)

        await card.locator('[data-test=copy-telegram]').click()
        await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toContain(name)
        const tg = await page.evaluate(() => navigator.clipboard.readText())
        expect(tg).toContain(`Username: \`${name}\``)
        expect(tg).toMatch(/\n📲 Setup: http:\/\/[^/]+\/i\/[A-Za-z0-9]{10}\?lang=en$/)
        await card.locator('[data-test=copy-plain]').click()
        await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).not.toContain('`')
        const plain = await page.evaluate(() => navigator.clipboard.readText())
        expect(plain).toBe(tg.replace(/`/g, ''))
        await card.locator('[data-test=copy-html]').click()
        const readHtml = () => page.evaluate(async () => {
          const items = await navigator.clipboard.read()
          const item = items.find((i) => i.types.includes('text/html'))
          return item ? await (await item.getType('text/html')).text() : ''
        })
        await expect.poll(readHtml, { timeout: 5000 }).toContain('<code>')
        const html = await readHtml()
        expect(html).toContain(`<code>${name}</code>`)
        expect(html).toContain('>📲 Setup</a>')
        await expect(card.locator('.html-preview code').first()).toBeVisible()
        if (w === 390) await page.screenshot({ path: `${SHOTS}/message-${w}-${lang}-${theme}.png`, fullPage: false })
        await page.keyboard.press('Escape')
      }
    }
    await ctx.close()
  })
}


test('setup guide: a picture on a step shows next to that step on /g', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await login(page)
  await page.goto('/settings')
  const box = page.locator('[data-test=guide-manager]')
  await box.locator('[data-test=guide-method] label:has(input[value=android-strongswan])').click()
  const step = box.locator('[data-test=guide-step-import]')
  // a 2x2 red PNG, made here (no file from the disk)
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP8z8DAwMDAxMDAwMDAAAANHQEDasKb6QAAAABJRU5ErkJggg==', 'base64')
  const chooser = page.waitForEvent('filechooser')
  await step.getByRole('button').first().click()
  await (await chooser).setFiles({ name: 'step.png', mimeType: 'image/png', buffer: png })
  await expect(step.locator('.gitem')).toHaveCount(1)
  await step.locator('.gitem input[dir=ltr]').fill('Tap Import')
  await step.locator('.gitem input[dir=ltr]').blur()
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${SHOTS}/settings-guide-1280-en.png`, fullPage: true })
  await page.goto('/g?d=android&lang=en')
  const shown = page.locator('#su-android [data-step-key=import] [data-carousel] img')
  await expect(shown).toHaveCount(1)
  await expect(page.locator('#su-android [data-step-key=import] figcaption')).toContainText('Tap Import')
  // the other steps keep the pictures shipped with the panel
  await expect(page.locator('#su-android [data-step-key=connect] [data-carousel] img[src*="/static/vpn/guide/android-strongswan/connect-1.webp"]')).toHaveCount(1)
  await expect(page.locator('#su-android [data-step-key=connect] img[src*="/g/img/"]')).toHaveCount(0)
  // a step with default pictures: «Replace» with an own picture, then «Reset to default»
  await page.goto('/settings')
  await box.locator('[data-test=guide-method] label:has(input[value=android-strongswan])').click()
  const inst = box.locator('[data-test=guide-step-connect]')
  await expect(inst.locator('[data-test=uses-default]')).toBeVisible()
  await expect(inst.locator('[data-test=guide-defaults] img')).toHaveCount(2)
  await page.screenshot({ path: `${SHOTS}/settings-guide-defaults-1280-en.png`, fullPage: true })
  const chooser2 = page.waitForEvent('filechooser')
  await inst.getByRole('button', { name: /Replace/ }).click()
  await (await chooser2).setFiles({ name: 'own.png', mimeType: 'image/png', buffer: png })
  await expect(inst.locator('.gitem')).toHaveCount(1)
  await expect(inst.locator('[data-test=guide-defaults]')).toHaveCount(0)
  await inst.locator('[data-test=reset-default]').click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-dangerous').click()
  await expect(inst.locator('[data-test=guide-defaults] img')).toHaveCount(2)
  await expect(inst.locator('.gitem')).toHaveCount(0)
  // clean up so the other runs start the same
  await page.goto('/settings')
  await page.locator('[data-test=guide-manager] [data-test=guide-method] label:has(input[value=android-strongswan])').click()
  await page.locator('[data-test=guide-manager] .gitem .ant-btn-dangerous').click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-dangerous').click()
  await expect(page.locator('[data-test=guide-manager] .gitem')).toHaveCount(0)
})

const UA = {
  ios: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1',
  android: 'Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36',
}
const PLAY_IKEV2 = 'https://play.google.com/store/apps/details?id=com.brooog.vpn'

async function makeUser(page, username, loginType) {
  return page.evaluate(async ([n, ty]) => {
    const token = document.cookie.match(/csrftoken=([^;]+)/)[1]
    const r = await fetch('/api/users/', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
      body: JSON.stringify({ username: n, login_type: ty, password: '' }) })
    return r.json()
  }, [username, loginType])
}

test('setup page /i/<token> at 390 px as iPhone and Android, EN + FA', async ({ browser, page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await login(page)
  const d = await makeUser(page, `su${RUN}`, 'both')
  // the worker issues the certificate within a few seconds; then strongSwan gets the certificate profile
  await expect.poll(async () => (await (await page.request.get(`/api/users/${d.user.id}/delivery/`)).json()).pending, { timeout: 30000 }).toBe(false)
  const card = await (await page.request.get(`/api/users/${d.user.id}/delivery/`)).json()
  const path = new URL(card.setup_link).pathname
  expect(path).toMatch(/^\/i\/[A-Za-z0-9]{10}$/)
  const qr = await page.request.get(card.setup_qr_png)
  expect(qr.headers()['content-type']).toBe('image/png')

  for (const [platform, ua] of Object.entries(UA)) {
    const ctx = await browser.newContext({ userAgent: ua, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
      deviceScaleFactor: 2, permissions: ['clipboard-read', 'clipboard-write'] })
    const p = await ctx.newPage()
    for (const lang of ['en', 'fa']) {
      for (const theme of ['light', 'dark']) {
        await p.goto(`${path}?lang=${lang}`)
        await p.evaluate((th) => { document.documentElement.dataset.theme = th }, theme)
        const tag = `${platform} ${lang} ${theme}`
        const pane = p.locator(`#su-${platform}`)
        await expect(pane, tag).toBeVisible()
        await expect(p.locator('[data-tabs]'), tag).toBeHidden()
        await expect(p.locator('#su-windows'), tag).toBeHidden()
        await expect(p.locator('[data-test=status-line]'), tag).toBeVisible()
        await expect(pane.locator('.su-main .su-badge'), tag).toContainText(lang === 'fa' ? 'پیشنهادی' : 'Recommended')
        const main = platform === 'ios' ? (lang === 'fa' ? 'اپ IKEv2' : 'IKEv2 app') : (lang === 'fa' ? 'اپ strongSwan' : 'strongSwan app')
        await expect(pane.locator('.su-main .su-title'), tag).toContainText(main)
        // both methods are closed accordion bars; the recommended one first
        await expect(pane.locator('details.su-acc'), tag).toHaveCount(2)
        await expect(pane.locator('details.su-acc[open]'), tag).toHaveCount(0)
        await expect(pane.locator('details.su-acc').first(), tag).toHaveClass(/su-main/)
        await expect(pane.locator('.su-main [data-step-key]').first(), tag).toBeHidden()
        const bar = await pane.locator('.su-main > summary').boundingBox()
        expect(bar.height, `${tag} big tap target`).toBeGreaterThanOrEqual(64)
        await pane.screenshot({ path: `${SHOTS}/setup-390-${platform}-bars-${lang}-${theme}.png` })
        // tap the recommended bar: it opens (and its name goes into the URL hash)
        await pane.locator('.su-main > summary').click()
        await expect(pane.locator('.su-main'), tag).toHaveAttribute('open', '')
        await expect(pane.locator('.su-main [data-step-key=install]'), tag).toBeVisible()
        expect(new URL(p.url()).hash, tag).toBe(platform === 'ios' ? '#ikev2' : '#strongswan')
        await p.waitForTimeout(350)  // the slide animation
        expect((await p.content()).replaceAll(PLAY_IKEV2, ''), tag).not.toMatch(/brooog/i)
        if (platform === 'android') await expect(pane.locator('.su-main [data-step-key=cert] .su-val'), tag).toHaveCount(0)  // passwordless copy: nothing to type
        // step 1: the app icon, the store badge and (Android) the direct download, all icons loaded
        const install = pane.locator('.su-main [data-step-key=install]')
        if (platform === 'android') {
          await expect(install.locator('[data-test=store-google]'), tag).toBeVisible()
          await expect(install.locator('[data-test=apk-strongswan]'), tag).toBeVisible()
          await expect(install.locator('[data-test=apk-strongswan]'), tag).toContainText(lang === 'fa' ? 'دانلود مستقیم (APK)' : 'Direct download (APK)')
          await expect(install.locator('.su-apk-meta').first(), tag).toContainText('v2.7.0')
          await expect(install, tag).not.toContainText('GPL')  // the GPL line is in the footer
          await expect(p.locator('.su-gpl'), tag).toContainText('strongSwan')
          await expect(p.locator('.su-gpl a'), tag).toHaveAttribute('href', 'https://github.com/strongswan/strongswan')
          await expect(install.locator('[data-test=apk-strongswan] small'), tag).toHaveCount(0)  // one label only
          await expect(install.locator('img[src*="/static/vpn/guide/"]'), tag).toHaveCount(0)  // no picture on strongSwan step 1
        } else {
          await expect(install.locator('[data-test=store-apple]'), tag).toBeVisible()
          await expect(install.locator('[data-test^=apk-]'), tag).toHaveCount(0)
          await expect(pane.locator('.su-main [data-step-key=ca]'), tag).toHaveCount(0)  // no certificate step in the IKEv2 app
        }
        // [icon] [badge] [badge]: same height as the icon, natural width, on the icon's row, from the start side
        const icon = await install.locator('.su-get > .app-ico').boundingBox()
        const badges = install.locator('.su-get .store')
        for (let i = 0; i < await badges.count(); i++) {
          const b = await badges.nth(i).boundingBox()
          expect(Math.abs(b.height - icon.height), `${tag} badge ${i} height`).toBeLessThanOrEqual(1)
          expect(b.width, `${tag} badge ${i} width`).toBeGreaterThanOrEqual(170)
          expect(b.width, `${tag} badge ${i} width`).toBeLessThanOrEqual(230)
          if (i === 0) {
            expect(Math.abs(b.y - icon.y), `${tag} first badge on the icon's row`).toBeLessThanOrEqual(1)
            if (lang === 'fa') expect(b.x + b.width, `${tag} start side`).toBeLessThan(icon.x)
            else expect(b.x, `${tag} start side`).toBeGreaterThan(icon.x + icon.width)
            expect(Math.abs(b.x - (lang === 'fa' ? icon.x - 10 - b.width : icon.x + icon.width + 10)), `${tag} next to the icon`).toBeLessThanOrEqual(2)
          }
        }
        // step pictures are previews: at most ~300 px wide and 420 px high on a phone
        for (const img of await pane.locator('.su-main .gimg img').all()) {
          const r = await img.boundingBox()
          if (!r) continue
          expect(r.width, `${tag} picture width`).toBeLessThanOrEqual(300)
          expect(r.height, `${tag} picture height`).toBeLessThanOrEqual(421)
        }
        await pane.locator('.su-main').screenshot({ path: `${SHOTS}/setup-390-${platform}-card-${lang}-${theme}.png` })
        await expect.poll(() => p.evaluate(() => [...document.querySelectorAll('.su-pane.on .su-main .app-ico img')]
          .every((i) => i.complete && i.naturalWidth > 0)), { message: `${tag} icons` }).toBe(true)
        await install.screenshot({ path: `${SHOTS}/setup-390-${platform}-step1-${lang}-${theme}.png` })
        await noSidewaysScroll(p, `setup ${tag}`)
        expect(await p.evaluate(OVERFLOW_JS, '.cust'), `setup ${tag}`).toEqual([])
        await p.screenshot({ path: `${SHOTS}/setup-390-${platform}-${lang}-${theme}.png`, fullPage: true })
        if (theme === 'dark') continue
        // a value's copy button copies exactly the value
        // (Android strongSwan with a certificate login has no value at all: checked on the iPhone page then)
        if (await pane.locator('.su-main .su-val').count()) {
          const first = pane.locator('.su-main .su-val').first()
          const value = (await first.locator('.fv').innerText()).trim()
          await first.locator('button').click()
          await expect.poll(() => p.evaluate(() => navigator.clipboard.readText()), { message: tag }).toBe(value)
        }
        // carousel arrows point outward on screen (‹ at the left edge, › at the right), only the useful ones are shown
        for (const car of await pane.locator('.su-main [data-carousel]').all()) {
          const shown = await car.locator('.garrow:visible').all()
          for (const b of shown) {
            const [box, cbox] = [await b.boundingBox(), await car.boundingBox()]
            const atLeft = box.x - cbox.x < cbox.width / 2
            expect(await b.innerText(), `${tag} arrow side`).toBe(atLeft ? '‹' : '›')
          }
          expect(await car.locator('.garrow.prev:visible').count(), `${tag} no prev at the start`).toBe(0)
          if (lang === 'fa' && shown.length) {  // in RTL "next" is the left one
            const box = await car.locator('.garrow.next').boundingBox()
            expect(box.x - (await car.boundingBox()).x, `${tag} next on the left`).toBeLessThan(60)
          }
        }
        // the other method opens and the first one closes: one open at a time
        await pane.locator('details.su-other summary').click()
        await expect(pane.locator('details.su-other'), tag).toHaveAttribute('open', '')
        await expect(pane.locator('.su-main'), tag).not.toHaveAttribute('open', '')
        await expect(pane.locator('details.su-acc[open]'), tag).toHaveCount(1)
        expect(new URL(p.url()).hash, tag).toBe(platform === 'ios' ? '#profile' : '#ikev2')
        await p.waitForTimeout(350)
        await pane.locator('details.su-other').screenshot({ path: `${SHOTS}/setup-390-${platform}-other-open-${lang}-${theme}.png` })
        // a shared link with the hash opens that method
        await p.goto(`${path}?lang=${lang}#${platform === 'ios' ? 'profile' : 'ikev2'}`)
        await expect(pane.locator('details.su-other'), tag).toHaveAttribute('open', '')
        await expect(pane.locator('.su-main'), tag).not.toHaveAttribute('open', '')
        // tapping the open bar closes it
        await pane.locator('details.su-other summary').click()
        await expect(pane.locator('details.su-acc[open]'), tag).toHaveCount(0)
        expect(new URL(p.url()).hash, tag).toBe('')
        // «Not your device?» shows the tabs
        await noSidewaysScroll(p, `setup other way ${tag}`)
        await p.screenshot({ path: `${SHOTS}/setup-390-${platform}-${lang}-other.png`, fullPage: true })
        await p.locator('[data-show-tabs]').click()
        await expect(p.locator('[data-tabs]'), tag).toBeVisible()
        await p.locator('[data-ptab=windows]').click()
        await expect(p.locator('#su-windows'), tag).toBeVisible()
        await expect(pane, tag).toBeHidden()
      }
    }
    await ctx.close()
  }

  // iPadOS asks for the desktop page ("Macintosh") but has a touch screen: the iPhone methods, no tabs
  const ipad = await browser.newContext({ viewport: { width: 820, height: 1180 }, hasTouch: true,
    userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15' })
  await ipad.addInitScript(() => Object.defineProperty(Navigator.prototype, 'maxTouchPoints', { get: () => 5 }))
  const ip = await ipad.newPage()
  await ip.goto(`${path}?lang=en`)
  await expect(ip.locator('#su-ios')).toBeVisible()
  await expect(ip.locator('[data-tabs]')).toBeHidden()
  await ipad.close()

  // a computer: tabs, Windows open
  const pc = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const pp = await pc.newPage()
  await pp.goto(`${path}?lang=fa`)
  await expect(pp.locator('[data-tabs]')).toBeVisible()
  await expect(pp.locator('#su-windows')).toBeVisible()
  await pp.screenshot({ path: `${SHOTS}/setup-1280-desktop-fa.png`, fullPage: true })
  await pc.close()
})

test('password-only users: the Share hint and the bulk «Add Android file login»', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await login(page)
  const one = await makeUser(page, `hc${RUN}a`, 'eap')
  expect(one.android_hint).toBe(true)
  await page.goto(`/users/${one.user.id}`)
  await page.locator('[data-test=open-share]').click()
  const card = page.locator('[data-test=delivery]')
  await expect(card.locator('[data-test=android-hint]')).toContainText('strongSwan will ask for the password')
  await page.waitForTimeout(500) // the modal's opening animation
  await page.screenshot({ path: `${SHOTS}/android-hint-1280-en.png` })
  await card.locator('[data-test=add-cert]').click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-primary').click()
  await expect(card.locator('[data-test=android-hint]')).toHaveCount(0)
  // the worker makes the certificate and its passwordless copy; then the card stops waiting
  await expect.poll(async () => {
    const d = await (await page.request.get(`/api/users/${one.user.id}/delivery/`)).json()
    return [d.pending, d.user.has_eap, d.user.has_cert]
  }, { timeout: 30000 }).toEqual([false, true, true])
  const sswan = await page.request.get(`/api/users/${one.user.id}/delivery/`).then((r) => r.json())
    .then((d) => d.tabs.find((x) => x.key === 'android').sswan.url)
  const profile = await (await page.request.get(sswan)).json()
  expect(profile.type).toBe('ikev2-cert')
  expect(JSON.stringify(profile)).not.toMatch(/pass/i)

  // bulk: two more password-only users
  const ids = []
  for (const s of ['b', 'c']) ids.push((await makeUser(page, `hc${RUN}${s}`, 'eap')).user.id)
  await page.keyboard.press('Escape')
  await page.goto(`/users?q=hc${RUN}`)
  await expect(page.locator('.users-table .ant-table-row')).toHaveCount(3)
  await page.locator('.users-table .ant-table-thead .ant-checkbox-input').check()
  await page.locator('[data-test=bulk-add-cert]').click()
  await page.locator('.ant-modal-confirm-btns .ant-btn-primary').click()
  await expect(page.locator('.ant-message')).toContainText('Done for 2 users')
  for (const id of ids) {
    const u = await (await page.request.get(`/api/users/${id}/`)).json()
    expect([u.user.has_eap, u.user.has_cert]).toEqual([true, true])
  }
})

test('Share modal: the phone share sheet gets the message and the QR code', async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
    userAgent: 'Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36' })
  // a stand-in for the system share sheet: records what would be shared
  await ctx.addInitScript(() => {
    window.__shared = []
    navigator.share = async (d) => { window.__shared.push({ text: d.text, files: (d.files || []).map((f) => [f.name, f.type, f.size]) }) }
    navigator.canShare = (d) => !!d
  })
  const page = await ctx.newPage()
  await login(page)
  const d = await makeUser(page, `sh${RUN}`, 'eap')
  await page.goto(`/users/${d.user.id}`)
  await page.locator('[data-test=open-share]').click()
  const card = page.locator('[data-test=delivery]')
  await expect(card).toBeVisible()
  await expect(page.locator('.ant-drawer-title')).toHaveText('Share with the customer')
  await page.waitForTimeout(800) // the QR code PNG is fetched in advance
  await card.locator('[data-test=share-sheet]').click()
  const shared = await page.evaluate(() => window.__shared)
  expect(shared).toHaveLength(1)
  expect(shared[0].text).toContain('```\n' + d.user.username + '\n```')  // each value in its own triple-backtick block
  expect(shared[0].text).toMatch(/\/i\/[A-Za-z0-9]{10}\?lang=/)
  expect(shared[0].files).toHaveLength(1)
  expect(shared[0].files[0][1]).toBe('image/png')
  await page.screenshot({ path: `${SHOTS}/share-sheet-390-en.png` })
  await ctx.close()
})

test('desktop: no Share… button, the copy buttons stay', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.addInitScript(() => { delete Navigator.prototype.share })
  await login(page)
  const d = await makeUser(page, `sd${RUN}`, 'eap')
  await page.goto(`/users/${d.user.id}`)
  await page.locator('[data-test=open-share]').click()
  await expect(page.locator('.ant-modal-title')).toHaveText('Share with the customer')
  await expect(page.locator('[data-test=delivery]')).toBeVisible()
  await expect(page.locator('[data-test=share-sheet]')).toHaveCount(0)
})

test('users list: the Online column and red names for inactive users', async ({ browser }) => {
  const EXPECT = {  // username: [devices text, dot state, name colour state]
    'ul-online': ['1/2', 'on', 'is-active'], 'ul-offline': ['0/1', '', 'is-active'], 'ul-nolimit': ['1/∞', 'on', 'is-active'],
    'ul-expired': ['0/1', 'bad', 'is-inactive'], 'ul-quota': ['0/3', 'bad', 'is-inactive'], 'ul-disabled': ['0/1', 'bad', 'is-inactive'],
  }
  const TIPS = { 'ul-expired': 'Expired', 'ul-quota': 'Out of traffic', 'ul-disabled': 'Disabled' }
  for (const [w, h] of [[1280, 900], [390, 844]]) {
    for (const theme of ['light', 'dark']) {
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, ...(w < 500 ? { isMobile: true, hasTouch: true } : {}) })
      const page = await ctx.newPage()
      await login(page)
      await page.evaluate((th) => localStorage.setItem('ikev-theme', th), theme)
      const tag = `${w} ${theme}`
      // the worker marks expired / out of traffic and counts the fake sessions within a few seconds
      await expect.poll(async () => {
        const d = await (await page.request.get('/api/users/?q=ul-&page_size=50')).json()
        const by = Object.fromEntries(d.results.map((u) => [u.username, u]))
        return [by['ul-online']?.online, by['ul-expired']?.status, by['ul-quota']?.status]
      }, { timeout: 30000, message: tag }).toEqual([1, 'expired', 'quota'])
      await page.goto('/users?q=ul-&o=-online')
      if (w > 500) await expect(page.locator('.users-table thead')).toContainText('Online')
      await expect(page.locator(w > 500 ? '.users-table .status-tag' : '.ucard .status-tag')).toHaveCount(0)  // no status badge
      for (const [name, [devs, dot, cls]] of Object.entries(EXPECT)) {
        const cell = page.locator(`[data-test=online-${name}]`)
        await expect(cell, `${tag} ${name}`).toHaveText(devs)
        const d = cell.locator('.dot')
        if (dot) await expect(d, `${tag} ${name}`).toHaveClass(new RegExp(`\\b${dot}\\b`))
        else await expect(d, `${tag} ${name}`).not.toHaveClass(/\b(on|bad)\b/)
        await expect(page.locator(`[data-test=name-${name}]`), `${tag} ${name}`).toHaveClass(new RegExp(cls))
        if (TIPS[name]) {
          await expect(page.locator(`[data-test=name-${name}]`)).toHaveAttribute('aria-label', `${name} · ${TIPS[name]}`)
          await expect(d).toHaveAttribute('aria-label', `${TIPS[name]} · Offline`)
        }
      }
      await expect(page.locator('[data-test=online-ul-online] .dot')).toHaveAttribute('aria-label', 'Online')
      // sorted by online: active users first (most online first), the inactive ones last
      const names = await page.locator('[data-test^=name-ul-]').allInnerTexts()
      expect(names.slice(0, 3).sort(), tag).toEqual(['ul-nolimit', 'ul-offline', 'ul-online'])
      expect(names.slice(3).sort(), tag).toEqual(['ul-disabled', 'ul-expired', 'ul-quota'])
      // red is readable: the inactive name has a different colour from the active one
      const [ok, bad] = await Promise.all(['ul-online', 'ul-expired'].map((n) => page.locator(`[data-test=name-${n}]`).evaluate((e) => getComputedStyle(e).color)))
      expect(ok, tag).not.toBe(bad)
      await page.screenshot({ path: `${SHOTS}/users-list-${w}-${theme}.png`, fullPage: true })
      // the filter tabs still work
      await page.goto('/users?q=ul-&f=expired')
      await expect(page.locator('[data-test^=name-ul-]')).toHaveCount(1)
      await expect(page.locator('[data-test=name-ul-expired]')).toBeVisible()
      await ctx.close()
    }
  }
})

test('setup page: the iPhone IKEv2 overview picture, Persian only', async ({ browser, page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  await login(page)
  const d = await makeUser(page, `ov${RUN}`, 'eap')
  const path = new URL(d.setup_link).pathname
  for (const lang of ['fa', 'en']) {
    const ctx = await browser.newContext({ userAgent: UA.ios, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 })
    const p = await ctx.newPage()
    await p.goto(`${path}?lang=${lang}#ikev2`)  // the hash opens the IKEv2-app bar
    const card = p.locator('#su-ios .su-main')
    const ov = card.locator('[data-test=overview]')
    if (lang === 'fa') {
      await expect(ov).toBeVisible()
      await expect(card.locator('[data-carousel]')).toHaveCount(0)  // no pictures per step
      await expect(card.locator('.su-val')).toHaveCount(3)  // server, username, password with their copy buttons
      const [o, c] = [await ov.boundingBox(), await card.boundingBox()]
      expect(o.width).toBeLessThanOrEqual(480)
      expect(o.width).toBeGreaterThan(c.width - 60)  // the full card width on a phone
      await expect.poll(() => ov.locator('img').evaluate((i) => i.complete && i.naturalWidth > 1000)).toBe(true)
      await ov.click()  // full screen
      await expect(p.locator('#gfull')).toBeVisible()
      await p.locator('#gfull img').click()  // tap: real size, to look closer
      await expect(p.locator('#gfull')).toHaveClass(/zoomed/)
      await p.locator('#gfull [data-close]').click()
    } else {
      await expect(ov).toHaveCount(0)
    }
    await card.screenshot({ path: `${SHOTS}/setup-390-ios-overview-${lang}.png` })
    await ctx.close()
  }
})
