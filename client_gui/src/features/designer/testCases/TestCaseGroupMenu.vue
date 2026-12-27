<template>
  <!-- The groups a case can be moved to; the last line makes one. -->
  <span class="groups-menu" data-test="test-case-group-menu">
    <button v-for="group in groups" :key="group.groupId" type="button" :class="{ on: current === group.groupId }" :title="group.name" data-test="test-case-group-item" @click="emit('choose', group.groupId)">{{ group.name }}</button>
    <button type="button" :class="{ on: current === null }" data-test="test-case-group-item" @click="emit('choose', null)">{{ t('gui.designer.test_cases.no_group') }}</button>
    <button type="button" data-test="test-case-group-new" @click="emit('create')">{{ t('gui.designer.test_cases.make_group') }}</button>
  </span>
</template>
<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { FlowTestCaseGroup } from '@/features/document'
/** `current`: the case's group now (null: none); left out for several cases. */
defineProps<{ groups: readonly FlowTestCaseGroup[]; current?: string | null }>()
const emit = defineEmits<{ choose: [groupId: string | null]; create: [] }>()
const { t } = useI18n()
</script>
<style scoped>
button { display: block; width: 100%; box-sizing: border-box; overflow: hidden; padding: 7px 10px; border: 0; border-radius: 5px; background: none; color: inherit; font: inherit; text-align: left; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
button:hover, .on { background: var(--fg2-selected, #1f4264); } .on { font-weight: 700; }
button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
</style>
