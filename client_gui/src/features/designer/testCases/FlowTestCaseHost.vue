<template>
  <TestCaseWindow v-if="shown" :key="shown.id" :flow-id="shown.flowId" :flow-label="flowLabel(shown.flowId)" :card="shown.card"
    :read-only="isReadOnly(shown.flowId)" :minimized="minimized" @update:minimized="minimized = $event" @busy="hold" @close="close" @open-card="openCard" />
</template>
<script setup lang="ts">
// The Flow's test case window: one window, opened by the toolbar's [테스트] for the open Flow and by a scenario window's
// [테스트] for its card. The same button closes it again. Each opening starts from the whole list with nothing checked.
// While the window saves or deletes a case neither button does anything; a closed Flow tab or scenario window still closes it.
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { requestTestCardScenario, testCaseWindowBusy, testCaseWindowOpener, type TestCasePutCard } from '../inspector/features/testSpec/testCardSession'
import TestCaseWindow from './TestCaseWindow.vue'

const props = defineProps<{
  /** The open Flow. */
  flowId: string | null
  /** The Flows open in a tab; the window closes with its Flow's tab. */
  tabs: readonly { readonly flowId: string; readonly projectId: string }[]
  /** A Flow's number (`F27`). */
  flowLabel: (flowId: string) => string
  isReadOnly: (flowId: string) => boolean
  /** Shows a card of the Flow, selected; false when it is on no Canvas. */
  showCard: (flowId: string, nodeKey: string) => Promise<boolean>
}>()

const shown = shallowRef<{ id: number; flowId: string; card: TestCasePutCard | null } | null>(null)
const minimized = ref(false)
let opened = 0

function hold(value: boolean) { testCaseWindowBusy.value = value }
function close() { shown.value = null; hold(false) }
function press(flowId: string, card: TestCasePutCard | null) {
  if (testCaseWindowBusy.value) return
  const now = shown.value
  if (now && now.flowId === flowId && (now.card?.nodeKey ?? null) === (card?.nodeKey ?? null)) {
    if (minimized.value) minimized.value = false
    else close()
    return
  }
  minimized.value = false
  shown.value = { id: ++opened, flowId, card }
}
function toggle() { if (props.flowId !== null) press(props.flowId, null) }

const openForCard = (card: TestCasePutCard) => press(card.flowId, card)
testCaseWindowOpener.value = openForCard
onBeforeUnmount(() => { hold(false); if (testCaseWindowOpener.value === openForCard) testCaseWindowOpener.value = null })

watch(() => {
  const now = shown.value
  return !!now && (now.card?.open() === false || !props.tabs.some((tab) => tab.flowId === now.flowId))
}, (gone) => { if (gone) close() })

/** A card number: this window closes and that card's scenario window opens. */
async function openCard(nodeKey: string) {
  const flowId = shown.value?.flowId, projectId = props.tabs.find((tab) => tab.flowId === flowId)?.projectId
  if (!flowId || !projectId) return
  close()
  if (await props.showCard(flowId, nodeKey)) requestTestCardScenario({ projectId, flowId, nodeKey })
}

/** The window of the open Flow is open (the toolbar's button is lit). */
const isOpen = computed(() => shown.value !== null && shown.value.flowId === props.flowId)
defineExpose({ toggle, isOpen, isBusy: computed(() => testCaseWindowBusy.value) })
</script>
