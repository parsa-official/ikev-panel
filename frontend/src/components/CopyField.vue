<template>
  <div class="cf">
    <span class="cf-label">{{ label }}</span>
    <span class="cf-value ltr" :class="{ mono: secret }">{{ secret && !shown ? '••••••••' : value }}</span>
    <a-button v-if="secret" size="small" type="text" :aria-label="shown ? t('common.hide') : t('common.show')" @click="shown = !shown">
      <EyeInvisibleOutlined v-if="shown" /><EyeOutlined v-else />
    </a-button>
    <a-button size="small" type="text" :aria-label="t('common.copy_x', { x: label })" @click="copy(value, label)"><CopyOutlined /></a-button>
  </div>
</template>
<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { CopyOutlined, EyeInvisibleOutlined, EyeOutlined } from '@ant-design/icons-vue'
import { useFeedback } from '@/composables'
defineProps({ label: { type: String, required: true }, value: { type: [String, Number], required: true }, secret: Boolean })
const { t } = useI18n()
const { copy } = useFeedback()
const shown = ref(false)
</script>
<style scoped>
.cf { display: flex; align-items: center; gap: 6px; padding: 7px 10px; border: 1px solid var(--line); border-radius: 9px; background: var(--soft); min-width: 0; }
.cf + .cf { margin-top: 6px; }
.cf-label { color: var(--muted); font-size: 12.5px; flex: none; min-width: 84px; }
.cf-value { flex: 1 1 auto; min-width: 0; overflow-wrap: anywhere; font-weight: 600; text-align: start; }
</style>
