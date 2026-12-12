<template>
  <!-- Final container for the Designer's top band. the earlier change: stacks the
       real Header / Menu Bar / Toolbar parts and owns only their order and row heights. What
       each part shows comes from the Shell as props, and every part event passes straight up
       to the Shell — this container handles none of them itself. the earlier change the earlier implementation /
       v02.0043: the Shell's menu targets go to the Menu Bar (item availability) and the open
       Flow among them to the Toolbar (dimmed and unavailable without one); the recent Project /
       Group / Flow lists go to the Menu Bar's recent submenus. the earlier change the earlier implementation: the open Flow's
       server run status goes to the Toolbar's run dot (F2-1: with its waiting cards).
       the menu targets also go to
       the Toolbar's 정렬 / 배치 ▾ (the same availability as the Edit menu's 정렬 / 배치).
       the run phase goes to both (the run commands of each phase) and the run band (status,
       command, idle reason, executions) to the Toolbar, in place of 0056's waiting cards line. -->
  <header class="designer-top" data-test="designer-top">
    <DesignerHeader :project-name="projectName" :notifications-open="notificationsOpen" :notification-project-id="notificationProjectId" :notification-project="notificationProject" :flow-activity="flowActivity" @close-notifications="emit('close-notifications')" @command="emit('command', $event)" @search="emit('search', $event)" />
    <DesignerMenuBar
      :run-phase="runPhase"
      :density="density"
      :window-state="windowState"
      :targets="targets"
      :recent="recent"
      @command="emit('command', $event)"
      @toggle-panel="emit('toggle-panel', $event)"
      @show-tab="emit('show-tab', $event)"
      @update:density="emit('update:density', $event)"
      @open-recent="emit('open-recent', $event)"
    />
    <DesignerToolbar
      :run-phase="runPhase"
      :density="density"
      :zoom="zoom"
      :disabled="!targets.flow"
      :can-validate="canValidate"
      :can-archive="canArchive"
      :archive-busy="archiveBusy"
      :archive-reason="archiveReason"
      @archive="emit('archive')"
      :can-undo="targets.canUndo !== false"
      :can-redo="targets.canRedo !== false"
      :select-mode="selectMode"
      :targets="targets"
      :run-band="runBand"
      :run-refused="runRefused"
      :run-refused-reason="runRefusedReason"
      @command="emit('command', $event)"
      @update:density="emit('update:density', $event)"
      @update:zoom="emit('update:zoom', $event)"
    />
  </header>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useProjectStore } from '@/features/project'
import type { ExplorerProject } from '@/features/project/explorer/projectExplorerTree'
import DesignerHeader from '../top/DesignerHeader.vue'
import DesignerMenuBar from '../top/DesignerMenuBar.vue'
import DesignerToolbar from '../top/DesignerToolbar.vue'
import { NO_FLOW_AI_ACTIVITY, type FlowAiActivity } from '@/features/notifications/flowAiActivity'
import {
  EMPTY_RECENT_LISTS,
  type DesignerDensity,
  type DesignerMenuTargets,
  type DesignerRecentLists,
  type DesignerRecentRequest,
  type DesignerRunBand,
  type DesignerRunPhase,
  type DesignerSearchRequest,
  type DesignerTopCommand,
  type DesignerWindowPanel,
  type DesignerWindowState,
  type DesignerWindowTab,
} from '../top/designerTop'

const props = withDefaults(
  defineProps<{
    /** the open Flow's run phase. */
    notificationsOpen?: boolean
    notificationProjectId?: string | null
    notificationProject?: ExplorerProject | null
    /** F57-3 (Q-9): the AIs working in the open Flows (the bell's progress mark and the run tab's Q-answer rows). */
    flowActivity?: FlowAiActivity
    runPhase: DesignerRunPhase
    density: DesignerDensity
    /** Zoom of the active Flow's Canvas, in percent. */
    zoom: number
    windowState: DesignerWindowState
    /** Project context / chosen Group / open Flow. */
    targets: DesignerMenuTargets
    /** Recent Project / Group / Flow entries for the File menu (0043). */
    recent?: DesignerRecentLists
    /** flowgate.v02.0045 TR0020 rev2: the Toolbar's 검증 is available. */
    canValidate?: boolean
    canArchive?: boolean
    archiveBusy?: boolean
    archiveReason?: string
    /** flowgate.v02.0059 T#1: the Toolbar's [선택] mode is on (the Center session's). */
    selectMode?: boolean
    /** the open Flow's run band (runBandView), or null. */
    runBand?: DesignerRunBand | null
    /** 0090: the server refused this person `project.run`; the Toolbar's run buttons are off. */
    runRefused?: boolean
    runRefusedReason?: string
  }>(),
  { recent: () => EMPTY_RECENT_LISTS, flowActivity: () => NO_FLOW_AI_ACTIVITY, canValidate: false, selectMode: false, runBand: null, runRefused: false, runRefusedReason: '' },
)

// F148-3: the Header names the active tab's project (the Shell's projectId, also the notifications').
const projectStore = useProjectStore()
const projectName = computed(() => {
  const pid = props.notificationProjectId
  if (!pid) return null
  return projectStore.projects.find((project) => project.id === pid)?.name
    || projectStore.recentProjects.find((project) => project.id === pid)?.name
    || props.notificationProject?.name || null
})

const emit = defineEmits<{
  'close-notifications': []
  archive: []
  command: [command: DesignerTopCommand]
  search: [request: DesignerSearchRequest]
  'toggle-panel': [panel: DesignerWindowPanel]
  'show-tab': [tab: DesignerWindowTab]
  'update:density': [density: DesignerDensity]
  /** A zoom preset of the Toolbar, in percent. */
  'update:zoom': [percent: number]
  'open-recent': [request: DesignerRecentRequest]
}>()
</script>

<style scoped>
/* Header 52px / Menu Bar 34px / Toolbar 66px, as drawn in 03-designer-shell-menubar-v3. The
   band sits above the Body so the open menus and the search panel draw over the work area;
   inside it, earlier rows sit above later ones (the search panel over the Menu Bar, a menu
   over the Toolbar). */
.designer-top {
  position: relative;
  z-index: 20;
  display: grid;
  grid-template-rows: 52px 34px 66px;
  grid-template-columns: minmax(0, 1fr);
  flex: none;
  min-width: 0;
  background: var(--fg2-panel);
}

.designer-top > :nth-child(1) {
  position: relative;
  z-index: 3;
}

.designer-top > :nth-child(2) {
  position: relative;
  z-index: 2;
}

.designer-top > :nth-child(3) {
  position: relative;
  z-index: 1;
}
</style>
