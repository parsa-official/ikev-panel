<template>
  <a-drawer v-if="isMobile" :open="!!ui.delivery" :title="t('delivery.title')" placement="bottom" height="92%" class="sheet" destroy-on-close @close="close">
    <a-skeleton v-if="!data" active :paragraph="{ rows: 8 }" />
    <DeliveryBody v-else :d="data" @changed="reload" />
    <template #footer>
      <div class="row">
        <a-button v-if="data" @click="openUser">{{ t('delivery.open_user') }}</a-button>
        <div class="grow"></div>
        <a-button type="primary" @click="close">{{ t('common.done') }}</a-button>
      </div>
    </template>
  </a-drawer>
  <a-modal v-else :open="!!ui.delivery" :title="t('delivery.title')" :width="720" centered destroy-on-close
    :body-style="{ maxHeight: '72vh', overflowY: 'auto', paddingInlineEnd: '6px' }" @cancel="close">
    <a-skeleton v-if="!data" active :paragraph="{ rows: 8 }" />
    <DeliveryBody v-else :d="data" @changed="reload" />
    <template #footer>
      <div class="row">
        <a-button v-if="data" @click="openUser">{{ t('delivery.open_user') }}</a-button>
        <div class="grow"></div>
        <a-button type="primary" @click="close">{{ t('common.done') }}</a-button>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import DeliveryBody from '@/components/DeliveryBody.vue'
import { api } from '@/api'
import { useFeedback, useIsMobile } from '@/composables'
import { useUi } from '@/stores/ui'

const { t } = useI18n()
const ui = useUi()
const router = useRouter()
const isMobile = useIsMobile()
const { fail } = useFeedback()
const data = ref(null)
let timer = null

async function load(id) {
  try {
    data.value = await api.get(`users/${id}/delivery/`)
  } catch (e) {
    fail(e)
    ui.closeDelivery()
  }
}

function schedule() {
  clearTimeout(timer)
  // the Android file is being made by the worker: refresh until it is ready
  if (data.value?.pending && ui.delivery) timer = setTimeout(async () => { if (ui.delivery) { await load(ui.delivery.id); schedule() } }, 4000)
}

watch(() => ui.delivery, async (v) => {
  clearTimeout(timer)
  data.value = null
  if (!v) return
  if (v.payload) data.value = v.payload
  else await load(v.id)
  schedule()
})
onBeforeUnmount(() => clearTimeout(timer))

async function reload() { if (ui.delivery) { await load(ui.delivery.id); schedule() } }
function close() { ui.closeDelivery() }
function openUser() {
  const id = ui.delivery?.id
  ui.closeDelivery()
  if (id) router.push({ name: 'user', params: { id } })
}
</script>
