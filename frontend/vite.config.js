// Builds the admin app into ../vpn/static/vpn/app/ (committed). Django serves the shell (vpn/views_spa.py) and reads
// manifest.json to find the hashed files. The server never runs Node.
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import Components from 'unplugin-vue-components/vite'
import { AntDesignVueResolver } from 'unplugin-vue-components/resolvers'
import { VitePWA } from 'vite-plugin-pwa'

const OUT = fileURLToPath(new URL('../vpn/static/vpn/app', import.meta.url))
const BASE = '/static/vpn/app/'
const DJANGO = process.env.DJANGO_URL || 'http://127.0.0.1:8000'

export default defineConfig(({ command }) => ({
  base: command === 'build' ? BASE : '/',
  plugins: [
    vue(),
    // only the Ant Design Vue components that are used end up in the bundle (its styles are CSS-in-JS)
    Components({ dts: false, resolvers: [AntDesignVueResolver({ importStyle: false, resolveIcons: true })] }),
    VitePWA({
      injectRegister: false, // registered in main.js from the admin root (Django serves <base>/sw.js)
      manifest: false, // Django serves a translated manifest with the right start_url
      filename: 'sw.js',
      workbox: {
        // static files only: never the HTML shell, never /api/ answers
        globPatterns: ['assets/**/*.{js,css,woff2,svg,png}'],
        modifyURLPrefix: { '': BASE },
        navigateFallback: null,
        runtimeCaching: [],
        cleanupOutdatedCaches: true,
        clientsClaim: true,
        skipWaiting: true,
        inlineWorkboxRuntime: true,
      },
    }),
  ],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  build: {
    outDir: OUT,
    emptyOutDir: true,
    manifest: 'manifest.json',
    assetsDir: 'assets',
    target: 'es2020',
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      input: 'src/main.js',
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/uplot')) return 'uplot'
          if (id.includes('node_modules/dayjs') || id.includes('node_modules/jalaliday')) return 'dates'
          if (id.includes('node_modules/ant-design-vue') || id.includes('node_modules/@ant-design') ||
              id.includes('node_modules/@babel/runtime') || id.includes('node_modules/@ctrl') || id.includes('node_modules/lodash') ||
              id.includes('node_modules/vue-types') || id.includes('node_modules/dom-align') || id.includes('node_modules/scroll-into-view') ||
              id.includes('node_modules/resize-observer') || id.includes('node_modules/stylis') || id.includes('node_modules/compute-scroll') ||
              id.includes('node_modules/throttle-debounce') || id.includes('node_modules/@emotion') || id.includes('node_modules/async-validator') ||
              id.includes('node_modules/array-tree-filter') || id.includes('node_modules/shallow-equal') || id.includes('node_modules/warning')) return 'antd'
          if (id.includes('node_modules/vue') || id.includes('node_modules/@vue') || id.includes('node_modules/pinia') ||
              id.includes('node_modules/vue-router') || id.includes('node_modules/vue-i18n') || id.includes('node_modules/@intlify')) return 'vue'
        },
      },
    },
  },
  server: {
    port: 5173,
    // npm run dev: the API and the files come from a Django dev server (VPN_BACKEND=fake python manage.py runserver)
    proxy: {
      '/api': { target: DJANGO, changeOrigin: false },
      '/static': { target: DJANGO, changeOrigin: false },
      '/legacy': { target: DJANGO, changeOrigin: false },
      '/s/': { target: DJANGO, changeOrigin: false },
    },
  },
  define: {
    __VUE_OPTIONS_API__: 'true',
    __VUE_PROD_DEVTOOLS__: 'false',
    __VUE_PROD_HYDRATION_MISMATCH_DETAILS__: 'false',
    __INTLIFY_JIT_COMPILATION__: 'true',
    __INTLIFY_DROP_MESSAGE_COMPILER__: 'false',
  },
}))
