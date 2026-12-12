<template>
  <!-- the windows of every test card with one open (testCardWindowCards), drawn by the Frame for as
       long as it lives whatever is selected: no card, another card, another tab. Each card's windows keep the target it
       was last selected as; a card leaves when its last window closes (its own close / save / cancel). -->
  <TestCardWindows v-for="[key, card] in cards" :key="key" :target="card" @idle="releaseTestCardWindows(key)" />
</template>
<script setup lang="ts">
import { computed, inject, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { INSPECTOR_HOST } from '../../inspectorHost'
import type { InspectorTarget } from '../../inspectorTarget'
import TestCardWindows from './TestCardWindows.vue'
import { editTestBrief, openTestBrief, TEST_BRIEF_NAME_KEY, testBriefLine } from './testBrief'
import { followTestCardWindows, releaseTestCardWindows, testBriefSettingOmitted, testCardScenarioRequest, testCardScenarioRequested, testCardWindowCards } from './testCardSession'
import { useTestCard } from './useTestCard'
const props = defineProps<{ target: InspectorTarget | null }>()
const cards = computed(() => [...testCardWindowCards.entries()])
watch(() => props.target, (target) => followTestCardWindows(target), { immediate: true })

// F81-9: the Canvas Scenario button's request — the selected card's scenario window opens once it can.
const requested = computed(() => testCardScenarioRequested(testCardScenarioRequest.value, props.target) ? props.target : null)
const requestedCard = useTestCard(() => requested.value)
watch(() => props.target, (target) => {
  if (testCardScenarioRequest.value && target && !testCardScenarioRequested(testCardScenarioRequest.value, target)) testCardScenarioRequest.value = null
})
const requestedWindow = computed(() => testCardScenarioRequest.value?.window ?? 'scenario')
watch(() => requestedWindow.value !== 'brief' && !!requested.value && !!requestedCard.value?.canOpen(requestedWindow.value as 'scenario' | 'report'), (ready) => {
  if (!ready || !requestedCard.value) return
  if (requestedCard.value.openWindow(requestedWindow.value as 'scenario' | 'report')) testCardScenarioRequest.value = null
}, { immediate: true })
// F81-30: the Canvas Instruction button's request — the Instruction opens as the Inspector line's Open (written) or ✎ (blank).
const { t } = useI18n()
const host = inject(INSPECTOR_HOST, null)
watch(() => (requestedWindow.value === 'brief' ? requested.value : null), (target) => {
  if (!target) return
  testCardScenarioRequest.value = null
  const brief = testBriefLine(target, testBriefSettingOmitted(requestedCard.value))
  if (brief.written) openTestBrief(target, brief)
  else editTestBrief(target, brief, t(TEST_BRIEF_NAME_KEY), host)
}, { immediate: true })
</script>
