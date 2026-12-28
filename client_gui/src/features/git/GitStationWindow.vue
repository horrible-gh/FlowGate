<template>
  <ModelessShell ref="shell" :open="open" :close-on-escape="!station?.asking" :minimized="minimized" :fill-screen="filled" :initial-x="place.x" :initial-y="place.y" :initial-width="place.width" :initial-height="place.height" :min-width="360" :min-height="280" kind-color="#52b788" @update:minimized="minimized = $event" @close="emit('close')">
    <template #header>{{ word('title') }}</template>
    <template #actions>
      <component :is="$slots.project" v-if="$slots.project && !minimized" />
      <IconButton v-if="canTab && !minimized" :label="word('to_tab')" :title="word('to_tab')" size="sm" data-modeless-action="to-tab" data-test="station-to-tab" @mousedown.stop @click="emit('to-tab')"><GitIcon name="tab" /></IconButton>
      <IconButton v-if="!minimized" class="station-fill" :label="word(filled ? 'unfill' : 'fill')" :title="word(filled ? 'unfill' : 'fill')" size="sm" data-modeless-action="fill" data-test="station-fill" @mousedown.stop @click="filled = !filled"><GitIcon :name="filled ? 'shrink' : 'grow'" /></IconButton>
    </template>
    <GitStation v-if="open && projectId" :key="reload" ref="station" :project-id="projectId" :read-only="readOnly" :start="start" :start-base="startBase" :changed="changed" @pick="emit('pick', $event)" @base="emit('base', $event)" @open-flow="openFlow" />
  </ModelessShell>
</template>

<script setup lang="ts">
// The small window of the Git station: its place and size around the station itself (GitStation.vue).
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../components/ui/IconButton.vue'
import ModelessShell from '../../components/ui/ModelessShell.vue'
import GitIcon from './GitIcon.vue'
import GitStation from './GitStation.vue'
import type { StationPick } from './stationGraph'
const props = defineProps<{
  open: boolean
  projectId: string | null
  readOnly: boolean
  /** The station can go on in a tab. */
  canTab?: boolean
  start?: StationPick | null
  startBase?: string | null
  changed?: () => void
  /** Another number reads the station from the start (its Git settings were saved). */
  reload?: number
}>()
const emit = defineEmits<{ close: []; 'to-tab': []; pick: [pick: StationPick | null]; base: [name: string | null] }>()
/** The project's part of the title bar. Drawn as a component: a slot passed on to the shell draws the shell again at every update of this window. */
defineSlots<{ project?: () => unknown }>()
const { t } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)
const station = ref<InstanceType<typeof GitStation> | null>(null)

// The shell reads the first size once, when it is made; a window that no longer fits is fitted again as it opens.
const fitted = (width: number, height: number) => {
  const w = Math.min(width, Math.max(0, window.innerWidth - 40))
  const h = Math.min(height, Math.max(0, window.innerHeight - 80))
  return { x: Math.round((window.innerWidth - w) / 2), y: Math.max(0, Math.round((window.innerHeight - h) / 3)), width: w, height: h }
}
const place = fitted(1100, 700)
const filled = ref(false)
const minimized = ref(false)
const shell = ref<InstanceType<typeof ModelessShell> | null>(null)
function fitOnOpen(): void {
  const now = shell.value?.geometry?.()
  if (now && (now.width > window.innerWidth || now.height > window.innerHeight)) shell.value?.setGeometry(fitted(now.width, now.height))
}
/** Keep the whole window on a screen that has become smaller. */
function keepInside(): void {
  const now = shell.value?.geometry?.()
  if (!now || !props.open || filled.value) return
  const width = Math.min(now.width, window.innerWidth)
  const height = Math.min(now.height, window.innerHeight)
  const x = Math.max(0, Math.min(now.x, window.innerWidth - width))
  const y = Math.max(0, Math.min(now.y, window.innerHeight - height))
  if (x !== now.x || y !== now.y || width !== now.width || height !== now.height) shell.value?.setGeometry({ x, y, width, height })
}
watch(filled, keepInside)
window.addEventListener('resize', keepInside)
onBeforeUnmount(() => window.removeEventListener('resize', keepInside))
watch(() => props.open, () => {
  minimized.value = false; filled.value = false
  if (props.open) { fitOnOpen(); keepInside() }
}, { immediate: true })

/** Show the Flow in the Designer; the window steps aside to the title bar, or it would cover it. */
function openFlow(flow: { flowId: string; flowName: string }): void {
  window.dispatchEvent(new CustomEvent('fg:open_flow', { detail: { ...flow, projectId: props.projectId } }))
  minimized.value = true
}
function restore(): void { minimized.value = false; shell.value?.bringToFront() }
defineExpose({ restore })
</script>

<style scoped>
/* A phone's screen has no edge to spare. */
@media (max-width: 600px) {
  :global(.ui-modeless-panel:has(.station) .ui-modeless-body) { padding:0 }
}
/* A phone's window already takes the whole screen. */
html[data-device^='phone'] .station-fill { display:none }
</style>
