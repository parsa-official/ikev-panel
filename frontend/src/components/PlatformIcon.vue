<template>
  <span v-if="svg" class="pico" aria-hidden="true" v-html="svg" />
</template>
<script setup>
// Logos of apple / android / windows / telegram (traced from the supplied pictures), inline so they follow the text colour.
import { computed } from 'vue'
import apple from '@/assets/icons/apple.svg?raw'
import android from '@/assets/icons/android.svg?raw'
import windows from '@/assets/icons/windows.svg?raw'
import telegram from '@/assets/icons/telegram.svg?raw'

const FILES = { apple, iphone: apple, ios: apple, android, windows, telegram }
const props = defineProps({ name: { type: String, required: true } })
const svg = computed(() => FILES[props.name] || '')
</script>
<style>
.pico { display: inline-flex; width: 1.15em; height: 1.15em; vertical-align: -.2em; flex: none; }
.pico svg { width: 100%; height: 100%; }
/* next to a label (buttons, tabs): the same 8px gap Ant Design leaves after its own icons, centred on the text line */
.ant-btn .pico { margin-inline-end: 8px; vertical-align: middle; position: relative; top: -1px; }
.ant-tabs-tab .pico { margin-inline-end: 6px; }
</style>
