<template>
  <div class="page"><a-result status="404" :title="t('notfound.title')" :sub-title="t('notfound.text')">
    <template #extra><a-button type="primary" @click="$router.push({ name: 'dashboard' })">{{ t('nav.dashboard') }}</a-button></template>
  </a-result></div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
</script>
