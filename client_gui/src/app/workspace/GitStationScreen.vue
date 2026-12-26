<template>
  <section class="git-screen" :style="zoomStyle(uiZoom)" data-test="git-station-screen">
    <header class="git-screen-head">
      <svg class="git-screen-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS.git" /></svg>
      <h1>{{ t('gui.git.station.title') }}</h1>
      <span class="git-screen-project" :title="projectName">{{ projectName }}</span>
      <IconButton v-if="projectId" :label="t('gui.git.station.to_window')" :title="t('gui.git.station.to_window')" size="sm" data-test="station-to-window" @click="emit('to-window')"><svg class="git-screen-icon" viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS.window" /></svg></IconButton>
    </header>
    <GitStation v-if="projectId" class="git-screen-body" :project-id="projectId" :read-only="false" :start="start" :start-base="startBase" :changed="changed" @pick="emit('pick', $event)" @base="emit('base', $event)" @conflicts="stationConflicts = $event" @open-flow="emit('open-flow', $event)" />
    <div v-else class="git-screen-none"><button type="button" class="git-screen-open" data-test="station-open-project" @click="projectStore.openDialog()">{{ t('gui.taskbar.pin_project') }}</button></div>
  </section>
</template>

<script setup lang="ts">
// The Git tab of the workspace: the Git station over the whole tab, on the project the Designer shows.
import { computed, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '@/components/ui/IconButton.vue'
import { uiZoom, zoomStyle } from '@/core/display/fontScale'
import { KIND_ICONS } from '@/core/overlay/modelessRegistry'
import { GitStation, type StationPick } from '@/features/git'
import { useProjectStore } from '@/features/project'
import { stationConflicts } from './gitStation'

const props = defineProps<{ projectId: string | null; start: StationPick | null; startBase: string | null; changed: () => void }>()
const emit = defineEmits<{
  pick: [pick: StationPick | null]
  base: [name: string | null]
  'to-window': []
  'open-flow': [flow: { flowId: string; flowName: string }]
}>()

const { t } = useI18n({ useScope: 'global' })
const projectStore = useProjectStore()
const projectName = computed(() => (props.projectId ? projectStore.projectNameOf(props.projectId) || props.projectId : ''))
onBeforeUnmount(() => { stationConflicts.value = 0 })
</script>

<style scoped>
.git-screen { display:flex; flex:1; flex-direction:column; min-width:0; min-height:0; background:var(--fg2-side, var(--fg2-panel)); color:var(--fg2-text) }
.git-screen-head { display:flex; flex:none; align-items:center; gap:8px; box-sizing:border-box; height:44px; padding:0 12px; border-bottom:1px solid var(--fg2-line); background:var(--fg2-bar, var(--fg2-panel)) }
.git-screen-head h1 { flex:none; margin:0; font-size:var(--fg2-fs-title); font-weight:700 }
.git-screen-project { flex:1; min-width:0; overflow:hidden; color:var(--fg2-muted); font-size:var(--fg2-fs-sub); text-overflow:ellipsis; white-space:nowrap }
.git-screen-icon { flex:none; width:18px; height:18px; fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round }
.git-screen-body { flex:1; min-height:0 }
.git-screen-body :deep(.station-columns) { border:0; border-radius:0 }
.git-screen-none { display:grid; flex:1; place-items:center }
.git-screen-open { height:32px; padding:0 14px; border:1px solid var(--fg2-line-strong); border-radius:var(--fg2-control-radius-sm); background:var(--fg2-control-surface-flat); color:var(--fg2-control-fg); font:inherit; font-weight:650; cursor:pointer }
.git-screen-open:focus-visible { outline:2px solid var(--fg2-focus); outline-offset:2px }
</style>
