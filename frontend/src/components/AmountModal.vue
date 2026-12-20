<template>
  <a-modal :open="open" :title="title" centered :ok-text="t('common.apply')" :cancel-text="t('common.cancel')" :width="380"
    @ok="submit" @cancel="emit('update:open', false)">
    <div class="chips">
      <a-button v-for="p in presets" :key="p" size="small" :type="value === p ? 'primary' : 'default'" @click="value = p">{{ num(p) }} {{ unit }}</a-button>
    </div>
    <a-input-number v-model:value="value" :min="min" :max="max" :step="step" class="ltr full mt-s" :addon-after="unit" data-test="amount-input" />
  </a-modal>
</template>
<script setup>
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { num } from '@/utils/format'
const props = defineProps({
  open: Boolean, title: { type: String, default: '' }, unit: { type: String, default: '' }, presets: { type: Array, default: () => [] },
  initial: { type: Number, default: 30 }, min: { type: Number, default: 1 }, max: { type: Number, default: 3650 }, step: { type: Number, default: 1 },
})
const emit = defineEmits(['update:open', 'submit'])
const { t } = useI18n()
const value = ref(props.initial)
watch(() => props.open, (o) => { if (o) value.value = props.initial })
function submit() {
  if (!value.value) return
  emit('submit', value.value)
  emit('update:open', false)
}
</script>
<style scoped>.chips { display: flex; flex-wrap: wrap; gap: 6px; } .full { width: 100%; }</style>
