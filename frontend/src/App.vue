<template>
  <a-config-provider :theme="antTheme" :direction="session.isFa ? 'rtl' : 'ltr'" :locale="antLocale">
    <a-app>
      <router-view v-if="route.meta.bare" />
      <AppLayout v-else>
        <router-view />
      </AppLayout>
    </a-app>
  </a-config-provider>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { theme } from 'ant-design-vue'
import enUS from 'ant-design-vue/es/locale/en_US'
import faIR from 'ant-design-vue/es/locale/fa_IR'
import AppLayout from '@/components/AppLayout.vue'
import { useSession } from '@/stores/session'

const route = useRoute()
const session = useSession()
const antLocale = computed(() => (session.isFa ? faIR : enUS))
const antTheme = computed(() => ({
  algorithm: session.theme === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm,
  token: {
    colorPrimary: '#0f766e',
    borderRadius: 8,
    fontFamily: session.isFa ? "Vazirmatn, Inter, system-ui, sans-serif" : "Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
    colorBgLayout: session.theme === 'dark' ? '#0b111d' : '#f3f5f8',
    colorBgContainer: session.theme === 'dark' ? '#141c2b' : '#ffffff',
  },
}))
</script>
