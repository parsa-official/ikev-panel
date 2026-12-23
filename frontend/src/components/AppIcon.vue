<template>
  <!-- an app's own icon (strongswan / ikev2) or the neutral profile mark, rounded like on a phone; decorative -->
  <span class="app-icon" :style="{ '--s': `${size}px` }" aria-hidden="true">
    <svg v-if="name === 'profile'" viewBox="0 0 48 48"><rect width="48" height="48" fill="#8e8e93" />
      <g fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round"><circle cx="24" cy="24" r="6.5" />
        <path d="M24 9v5M24 34v5M9 24h5M34 24h5M13.4 13.4l3.5 3.5M31.1 31.1l3.5 3.5M13.4 34.6l3.5-3.5M31.1 16.9l3.5-3.5" /></g></svg>
    <picture v-else><source type="image/webp" :srcset="`/static/vpn/apps/${name}-96.webp`"><img :src="`/static/vpn/apps/${name}-96.png`" alt="" :width="size" :height="size"></picture>
  </span>
</template>
<script setup>
defineProps({ name: { type: String, required: true }, size: { type: Number, default: 18 } })
</script>
<style scoped>
.app-icon { display: inline-block; width: var(--s); height: var(--s); border-radius: 22%; overflow: hidden; vertical-align: middle; flex: none;
  box-shadow: 0 0 0 1px rgba(0, 0, 0, .1); background: #fff; }
:global(html[data-theme='dark']) .app-icon { box-shadow: 0 0 0 1px rgba(255, 255, 255, .28); }
.app-icon svg, .app-icon img { display: block; width: 100%; height: 100%; }
</style>
