<template>
  <div class="limits">
    <a-form-item :label="daysLabel || t('limits.days')" v-bind="fieldState('days')">
      <div class="chips">
        <a-button v-for="d in daysPresets" :key="'d' + d" size="small" :type="model.days === d ? 'primary' : 'default'" @click="model.days = d">{{ num(d) }}</a-button>
        <a-button size="small" :type="model.days === null ? 'primary' : 'default'" @click="model.days = null">{{ t('limits.no_expiry') }}</a-button>
        <a-input-number v-model:value="model.days" :min="1" :max="3650" :precision="0" size="small" class="custom ltr" :placeholder="t('limits.custom')" :aria-label="t('limits.days')" />
      </div>
    </a-form-item>
    <a-form-item v-if="model.days" v-bind="fieldState('first_use')" class="tight">
      <a-checkbox v-model:checked="model.first_use">{{ t('limits.first_use') }}</a-checkbox>
      <div class="hint">{{ t('limits.first_use_help') }}</div>
    </a-form-item>
    <a-form-item :label="t('limits.traffic')" v-bind="fieldState('traffic_gb')">
      <div class="chips">
        <a-button v-for="g in gbPresets" :key="'g' + g" size="small" :type="model.traffic_gb === g ? 'primary' : 'default'" @click="model.traffic_gb = g">{{ num(g) }} GB</a-button>
        <a-button size="small" :type="model.traffic_gb === null ? 'primary' : 'default'" @click="model.traffic_gb = null">{{ t('users.unlimited') }}</a-button>
        <a-input-number v-model:value="model.traffic_gb" :min="0.1" :max="100000" :step="0.5" size="small" class="custom ltr" :placeholder="t('limits.custom')" :aria-label="t('limits.traffic')" />
      </div>
    </a-form-item>
    <div class="two">
      <a-form-item :label="t('limits.devices')" v-bind="fieldState('max_devices')">
        <a-input-number v-model:value="model.max_devices" :min="1" :max="100" :precision="0" class="full ltr" :placeholder="t('users.unlimited')" />
      </a-form-item>
      <a-form-item :label="t('limits.reset')" v-bind="fieldState('reset_interval')">
        <a-select v-model:value="model.reset_interval" :options="resetOptions" />
      </a-form-item>
    </div>
    <a-form-item :label="t('limits.note')" v-bind="fieldState('note')">
      <a-input v-model:value="model.note" :maxlength="200" />
    </a-form-item>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { num } from '@/utils/format'
import { useSession } from '@/stores/session'

const model = defineModel({ type: Object, required: true })
const props = defineProps({ errors: { type: Object, default: () => ({}) }, daysLabel: { type: String, default: '' } })
const { t } = useI18n()
const session = useSession()
const daysPresets = computed(() => session.settings.days_presets || [7, 30, 60, 90])
const gbPresets = computed(() => session.settings.gb_presets || [10, 30, 50, 100])
const resetOptions = computed(() => ['none', 'daily', 'weekly', 'monthly'].map((v) => ({ value: v, label: t('reset.' + v) })))

function fieldState(name) {
  const e = props.errors[name]
  return e ? { validateStatus: 'error', help: e.join(' ') } : {}
}
</script>

<style scoped>
.chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.custom { width: 110px; }
.full { width: 100%; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.hint { color: var(--muted); font-size: 12px; margin-top: 2px; }
.tight { margin-top: -8px; }
</style>
