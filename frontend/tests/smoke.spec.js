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
    await expect(preview).toContainText(`🔐 VPN – ${name}`)
    await expect(preview).not.toContainText('Remote ID')
    if (type !== 'cert') await expect(card.locator('[data-test=iphone-profile]')).toBeVisible()
    await card.locator('[data-test=copy-message]').click()
    const copied = await page.evaluate(() => navigator.clipboard.readText())
    expect(copied).toContain(`Username: ${name}`)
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
  await expect(row.locator('.status-tag')).toHaveText('Disabled')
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

for (const [w, h] of [[375, 812], [1024, 768], [1440, 900]]) {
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
          if (['/', '/users', '/settings'].includes(path)) {
            await page.screenshot({ path: `${SHOTS}/${path === '/' ? 'dashboard' : path.slice(1)}-${w}-${lang}-${theme}.png`, fullPage: true })
          }
        }
        // the card on this size
        await page.goto('/users')
        await page.waitForLoadState('networkidle')
        const cardBtn = page.getByRole('button', { name: lang === 'fa' ? 'کارت' : 'Card', exact: true }).first()
        if (await cardBtn.count()) {
          await cardBtn.click()
          await expect(page.locator('[data-test=delivery]')).toBeVisible()
          await page.waitForTimeout(500) // the opening animation
          await page.screenshot({ path: `${SHOTS}/card-${w}-${lang}-${theme}.png` })
          await page.keyboard.press('Escape')
        }
      }
    }
    await ctx.close()
  })
}
