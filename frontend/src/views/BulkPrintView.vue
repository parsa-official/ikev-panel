<template>
  <div class="print-page">
    <div class="no-print row bar">
      <a-button @click="router.back()">{{ t('common.back') }}</a-button>
      <div class="grow"></div>
      <a-button type="primary" @click="print"><PrinterOutlined /> {{ t('bulk.print') }}</a-button>
    </div>
    <div class="grid">
      <div v-for="r in rows" :key="r.id" class="pcard">
        <b class="ltr">{{ r.username }}</b>
        <div v-if="r.has_eap">{{ t('create.password') }}: <span class="ltr mono">{{ r.password }}</span></div>
        <div v-if="r.has_cert && r.p12_password">{{ t('detail.p12_password') }}: <span class="ltr mono">{{ r.p12_password }}</span></div>
        <div class="small">{{ t('bulk.status_files') }}</div>
        <div class="ltr small link">{{ r.link }}</div>
      </div>
    </div>
  </div>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { PrinterOutlined } from '@ant-design/icons-vue'
import { api } from '@/api'
import { useFeedback } from '@/composables'
const props = defineProps({ batch: { type: String, required: true } })
const { t } = useI18n()
const router = useRouter()
const { fail } = useFeedback()
const rows = ref([])
onMounted(async () => {
  try { rows.value = (await api.get(`batches/${props.batch}/`)).rows } catch (e) { fail(e) }
})
const print = () => window.print()
</script>
<style scoped>
.print-page { padding: 16px; background: #fff; color: #111; min-height: 100vh; }
.bar { margin-bottom: 16px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.pcard { border: 1px dashed #999; border-radius: 8px; padding: 10px 12px; break-inside: avoid; display: flex; flex-direction: column; gap: 3px; }
.link { overflow-wrap: anywhere; }
</style>
