import { createRouter, createWebHistory } from 'vue-router'
import { PANEL } from '@/panel'
import { useSession } from '@/stores/session'

const routes = [
  { path: '/', name: 'dashboard', component: () => import('@/views/DashboardView.vue'), meta: { nav: 'dashboard' } },
  { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue'), meta: { public: true, bare: true } },
  { path: '/users', name: 'users', component: () => import('@/views/UsersView.vue'), meta: { nav: 'users' } },
  { path: '/users/:id(\\d+)', name: 'user', component: () => import('@/views/UserDetailView.vue'), meta: { nav: 'users' }, props: true },
  { path: '/bulk', name: 'bulk', component: () => import('@/views/BulkCreateView.vue'), meta: { nav: 'users' } },
  { path: '/bulk/:batch([0-9a-f]{8})', name: 'batch', component: () => import('@/views/BulkResultView.vue'), meta: { nav: 'users' }, props: true },
  { path: '/bulk/:batch([0-9a-f]{8})/print', name: 'batch-print', component: () => import('@/views/BulkPrintView.vue'), meta: { bare: true }, props: true },
  { path: '/live', name: 'live', component: () => import('@/views/LiveView.vue'), meta: { nav: 'live' } },
  { path: '/psk', name: 'psk', component: () => import('@/views/PskView.vue'), meta: { nav: 'psk' } },
  { path: '/settings', name: 'settings', component: () => import('@/views/SettingsView.vue'), meta: { nav: 'settings' } },
  { path: '/:pathMatch(.*)*', name: 'notfound', component: () => import('@/views/NotFoundView.vue') },
]

export const router = createRouter({
  history: createWebHistory(PANEL.basePath),
  routes,
  scrollBehavior: (to, from, saved) => saved || { top: 0 },
})

router.beforeEach(async (to) => {
  const session = useSession()
  if (!session.checked) {
    try { await session.check() } catch { /* offline: show the login page */ }
  }
  if (to.meta.public) {
    return session.authenticated ? { name: 'dashboard' } : true
  }
  if (!session.authenticated) {
    return { name: 'login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (!session.meta) {
    try { await session.loadMeta() } catch { /* the page shows the error */ }
  }
  return true
})
