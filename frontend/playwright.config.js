// Smoke test of the built admin app against a throw-away Django (fake VPN backend). Uses the installed Google Chrome:
//   npm run build && npm run test:e2e        (screenshots go to screenshots/)
import { defineConfig } from '@playwright/test'

const PORT = process.env.E2E_PORT || '8799'
export default defineConfig({
  testDir: './tests',
  timeout: 120000,
  expect: { timeout: 10000 },
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: process.env.E2E_CHROME_PATH ? undefined : 'chrome',
    launchOptions: process.env.E2E_CHROME_PATH ? { executablePath: process.env.E2E_CHROME_PATH } : {},
    permissions: ['clipboard-read', 'clipboard-write'],
  },
  webServer: {
    command: `E2E_PORT=${PORT} sh tests/e2e-server.sh`,
    url: `http://127.0.0.1:${PORT}/api/session/`,
    reuseExistingServer: !!process.env.E2E_REUSE,
    timeout: 60000,
  },
})
