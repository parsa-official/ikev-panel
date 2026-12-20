<template>
  <div class="login-page">
    <div class="login-top row">
      <div class="grow"></div>
      <a-button type="text" class="lang" :aria-label="t('app.switch_language')" @click="toggleLang">{{ session.isFa ? 'EN' : 'فا' }}</a-button>
      <a-button type="text" :aria-label="t('app.switch_theme')" @click="session.setTheme(session.theme === 'dark' ? 'light' : 'dark')">
        <BulbFilled v-if="session.theme === 'dark'" /><BulbOutlined v-else />
      </a-button>
    </div>
    <a-card class="login-card" :bordered="false">
      <div class="brand"><span class="logo">⛨</span><h1>{{ t('app.name') }}</h1></div>
      <a-alert v-if="error" :type="locked ? 'error' : 'warning'" show-icon :message="error" class="mb" data-test="login-error" />
      <a-form layout="vertical" @submit.prevent="submit">
        <a-form-item :label="t('login.username')">
          <a-input v-model:value="username" name="username" autocomplete="username" class="ltr" size="large" autofocus />
        </a-form-item>
        <a-form-item :label="t('login.password')">
          <a-input-password v-model:value="password" name="password" autocomplete="current-password" class="ltr" size="large" />
        </a-form-item>
        <a-button type="primary" html-type="submit" size="large" block :loading="busy" :disabled="locked" data-test="login-submit">{{ t('login.submit') }}</a-button>
      </a-form>
    </a-card>
    <p class="muted small center">{{ session.version ? 'v' + session.version : '' }}</p>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { BulbFilled, BulbOutlined } from '@ant-design/icons-vue'
import { useSession } from '@/stores/session'

const { t } = useI18n()
const session = useSession()
const router = useRouter()
const route = useRoute()
const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
const locked = ref(false)
let unlockTimer = null

async function toggleLang() {
  try { await session.setLanguage(session.isFa ? 'en' : 'fa') } catch { /* cookie-only switch failed: keep going */ }
}

async function submit() {
  if (!username.value || !password.value) { error.value = t('login.fill_both'); return }
  busy.value = true
  error.value = ''
  try {
    await session.login(username.value, password.value)
    const next = typeof route.query.next === 'string' && route.query.next.startsWith('/') && !route.query.next.startsWith('//') ? route.query.next : '/'
    router.replace(next)
  } catch (e) {
    if (e.status === 429) {
      locked.value = true
      error.value = e.message
      clearTimeout(unlockTimer)
      unlockTimer = setTimeout(() => { locked.value = false }, (e.body.retry_after || 60) * 1000)
    } else if (e.status === 0) {
      error.value = t('common.network_error')
    } else {
      error.value = e.message || t('login.wrong')
    }
    password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.login-page { min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 16px; background: var(--bg); }
.login-top { position: fixed; top: 8px; inset-inline: 8px; }
.lang { font-weight: 700; }
.login-card { width: 100%; max-width: 380px; box-shadow: 0 10px 40px rgba(16, 24, 40, .08); }
.brand { display: flex; flex-direction: column; align-items: center; gap: 10px; margin-bottom: 18px; }
.brand h1 { font-size: 20px; margin: 0; }
.logo { width: 48px; height: 48px; border-radius: 14px; background: var(--brand); color: #fff; display: grid; place-items: center; font-size: 24px; }
.center { text-align: center; margin-top: 14px; }
</style>
