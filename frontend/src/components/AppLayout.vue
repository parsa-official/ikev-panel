<template>
  <a-layout class="shell">
    <header class="topbar no-print">
      <router-link :to="{ name: 'dashboard' }" class="brand" :aria-label="t('app.name')">
        <span class="logo">⛨</span><span class="brand-name">{{ t('app.short') }}</span>
      </router-link>
      <nav v-if="!isMobile" class="topnav" :aria-label="t('nav.main')">
        <router-link v-for="n in nav" :key="n.key" :to="n.to" :class="{ on: route.meta.nav === n.key }">
          <component :is="n.icon" /><span>{{ n.label }}</span>
        </router-link>
      </nav>
      <div class="grow"></div>
      <span v-if="!isMobile && session.server.address" class="server ltr" :title="t('app.server')">{{ session.server.address }}</span>
      <a-button type="text" class="tb-btn lang-btn" :aria-label="t('app.switch_language')" @click="toggleLang">{{ session.isFa ? 'EN' : 'فا' }}</a-button>
      <a-button type="text" class="tb-btn" :aria-label="t('app.switch_theme')" @click="toggleTheme">
        <BulbFilled v-if="session.theme === 'dark'" /><BulbOutlined v-else />
      </a-button>
      <a-button v-if="!isMobile" type="text" class="tb-btn" :aria-label="t('app.logout')" @click="logout"><LogoutOutlined /></a-button>
      <a-dropdown v-else :trigger="['click']" placement="bottomRight">
        <a-button type="text" class="tb-btn" :aria-label="t('app.more')"><MoreOutlined /></a-button>
        <template #overlay>
          <a-menu>
            <a-menu-item key="server" disabled><span class="ltr">{{ session.server.address }}</span></a-menu-item>
            <a-menu-item key="bulk" @click="router.push({ name: 'bulk' })"><UsergroupAddOutlined /> {{ t('nav.bulk') }}</a-menu-item>
            <a-menu-item key="legacy"><a :href="PANEL.legacyPath">{{ t('app.legacy') }}</a></a-menu-item>
            <a-menu-item key="logout" @click="logout"><LogoutOutlined /> {{ t('app.logout') }}</a-menu-item>
          </a-menu>
        </template>
      </a-dropdown>
    </header>

    <main class="main">
      <a-alert v-if="workerWarning" class="worker-alert no-print" type="warning" show-icon :message="workerWarning" banner />
      <slot />
    </main>

    <nav v-if="isMobile" class="bottombar no-print" :aria-label="t('nav.main')">
      <router-link v-for="n in nav" :key="n.key" :to="n.to" :class="{ on: route.meta.nav === n.key }">
        <component :is="n.icon" /><span>{{ n.short }}</span>
      </router-link>
    </nav>
    <a-button v-if="isMobile && showFab" class="fab no-print" type="primary" shape="circle" size="large" :aria-label="t('users.new')" @click="ui.openCreate()">
      <PlusOutlined />
    </a-button>

    <UserCreateDrawer />
    <DeliveryCard />
  </a-layout>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import {
  BulbFilled, BulbOutlined, DashboardOutlined, KeyOutlined, LogoutOutlined, MoreOutlined, PlusOutlined, SettingOutlined,
  TeamOutlined, ThunderboltOutlined, UsergroupAddOutlined,
} from '@ant-design/icons-vue'
import UserCreateDrawer from '@/components/UserCreateDrawer.vue'
import DeliveryCard from '@/components/DeliveryCard.vue'
import { useIsMobile, useFeedback } from '@/composables'
import { useSession } from '@/stores/session'
import { useUi } from '@/stores/ui'
import { PANEL } from '@/panel'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const session = useSession()
const ui = useUi()
const isMobile = useIsMobile()
const { fail } = useFeedback()

const nav = computed(() => [
  { key: 'dashboard', to: { name: 'dashboard' }, icon: DashboardOutlined, label: t('nav.dashboard'), short: t('nav.dashboard_short') },
  { key: 'users', to: { name: 'users' }, icon: TeamOutlined, label: t('nav.users'), short: t('nav.users') },
  { key: 'live', to: { name: 'live' }, icon: ThunderboltOutlined, label: t('nav.live'), short: t('nav.live_short') },
  { key: 'psk', to: { name: 'psk' }, icon: KeyOutlined, label: t('nav.psk'), short: t('nav.psk_short') },
  { key: 'settings', to: { name: 'settings' }, icon: SettingOutlined, label: t('nav.settings'), short: t('nav.settings') },
])
const showFab = computed(() => ['dashboard', 'users'].includes(route.name))
const workerWarning = computed(() => {
  const h = session.meta?.worker?.health
  if (h === 'never') return t('worker.never')
  if (h === 'stale') return t('worker.stale')
  return ''
})

async function toggleLang() {
  try { await session.setLanguage(session.isFa ? 'en' : 'fa') } catch (e) { fail(e) }
}
function toggleTheme() { session.setTheme(session.theme === 'dark' ? 'light' : 'dark') }
async function logout() {
  try { await session.logout() } catch { /* the session is gone anyway */ }
  router.replace({ name: 'login' })
}
</script>

<style scoped>
.shell { min-height: 100vh; background: var(--bg); }
.topbar { position: sticky; top: 0; z-index: 50; height: var(--topbar); display: flex; align-items: center; gap: 6px;
  padding: 0 16px; background: var(--card); border-bottom: 1px solid var(--line); }
.brand { display: flex; align-items: center; gap: 8px; color: var(--ink); font-weight: 700; text-decoration: none; margin-inline-end: 12px; }
.logo { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; background: var(--brand); color: #fff; font-size: 16px; }
.topnav { display: flex; gap: 2px; }
.topnav a { display: flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 8px; color: var(--muted); text-decoration: none; white-space: nowrap; }
.topnav a:hover { color: var(--ink); background: var(--soft); }
.topnav a.on { color: var(--brand); background: color-mix(in srgb, var(--brand) 10%, transparent); font-weight: 600; }
.server { color: var(--muted); font-size: 12.5px; padding: 3px 10px; border: 1px solid var(--line); border-radius: 999px; margin-inline-end: 4px; }
.tb-btn { color: var(--muted); }
.lang-btn { font-weight: 700; min-width: 40px; }
.main { min-width: 0; }
.worker-alert { margin: 0; }
.bottombar { position: fixed; inset-inline: 0; bottom: 0; z-index: 60; height: calc(var(--bottombar) + env(safe-area-inset-bottom));
  padding-bottom: env(safe-area-inset-bottom); display: grid; grid-template-columns: repeat(5, 1fr); background: var(--card);
  border-top: 1px solid var(--line); }
.bottombar a { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px; color: var(--muted);
  text-decoration: none; font-size: 11px; min-width: 0; }
.bottombar a :deep(.anticon) { font-size: 20px; }
.bottombar a span { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bottombar a.on { color: var(--brand); font-weight: 600; }
.fab { position: fixed; inset-inline-end: 18px; bottom: calc(var(--bottombar) + 18px + env(safe-area-inset-bottom)); z-index: 61;
  width: 56px !important; height: 56px !important; box-shadow: 0 8px 24px rgba(15, 118, 110, .35); }
.fab :deep(.anticon) { font-size: 22px; }
@media (max-width: 1200px) { .server { display: none; } }
@media (max-width: 920px) { .topnav a span { display: none; } .topnav a { padding: 8px 10px; } }
@media (max-width: 767px) { .topbar { padding: 0 8px; } .brand { margin-inline-end: 0; } }
</style>
