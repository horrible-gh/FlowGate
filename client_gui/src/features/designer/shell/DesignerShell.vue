<template>
  <!-- Designer Shell: the Designer route screen.
       DesignerShell > Top + Body, Body > Left + Center + Right, Center > Workspace + Bottom.
       The Left Dock (0023/0024 Explorers) and the Workspace (0026 Designer Center: Flow Tabs +
       read-only Canvas) are real; Top was the final container with a placeholder inside.
       the Bottom Dock holds the real Inspector Frame (v7) next to a
       Minimap placeholder. the earlier change: the Right Dock is the Tool Panel holding the
       real Palette / Conversation / Git parts, fed the same Project and active Flow as the
       left Dock. the earlier change: the Top holds the real Header / Menu Bar / Toolbar.
       v02.0042: until a Flow is open the Designer shows its initial
       unselected state — every area keeps its frame, the work controls are unavailable and
       nothing is unfolded. A plain selection in the Project Explorer does not change that.
       flowgate.v02.0043: the File menu is connected — its dialogs (Group / Flow 열기, 새 Group /
       Flow) are mounted here and act on the same Project context, Explorer and Center.
       the left / right Dock widths and the bottom Dock height follow the
       Body / CenterColumn resize handles; the Shell clamps each drag into the layout bounds.
       the one Designer context menu (contextMenu/) is installed here — its host and view, and the
       connectors the five areas reach through inject; a chosen command runs through the paths below.
       (2-B): the windows of its 11 existing server commands are mounted here too (the connector's). -->
  <!-- F160-3: 전체 (the Designer font size) zooms everything in here; the Canvas area undoes it (DesignerCenter). -->
  <div class="designer-shell" data-test="designer-shell" :style="shellZoomStyle" @keydown.esc="selectedPalette = null">
    <FlowAttachmentHost ref="attachmentHost" :key="projectStore.designerSessionOwner ?? ''"
      :flow-id="center.state.activeFlowId" :project-id="projectId"
      :title="center.state.tabs.find(tab => tab.flowId === center.state.activeFlowId)?.name ?? ''"
      :is-read-only="id => center.isFlowReadOnly(id)" :is-archived="id => center.isFlowArchived?.(id) ?? null" />
    <!-- 0078: the Flow terminal windows (admins only; the toolbar's [터미널]). -->
    <FlowTerminalHost ref="terminalHost" :key="`terminal:${projectStore.designerSessionOwner ?? ''}`"
      :flow-id="center.state.activeFlowId" :tabs="center.state.tabs" :fill-target="terminalFillTarget" />
    <DesignerTop
      :notifications-open="notificationsOpen"
      :notification-project-id="projectId"
      :notification-project="notificationProject"
      :flow-activity="flowActivity"
      @close-notifications="notificationsOpen = false"
      :run-phase="runPhase"
      :density="top.density"
      :zoom="zoom"
      :window-state="menuWindowState"
      :targets="menuTargets"
      :recent="recent"
      :can-validate="center.activeCanValidate.value"
      :can-archive="archiveState?.eligible === true && !archiveRunActive"
      :archive-busy="!!projectStore.archiveBusy[center.state.activeFlowId ?? '']"
      :archive-reason="archiveReason"
      @archive="archiveActiveFlow"
      :select-mode="center.selectMode.value"
      :run-band="runBand"
      :run-refused="runRefusal !== null"
      :run-refused-reason="runRefusalText"
      @command="onTopCommand"
      @toggle-panel="onTogglePanel"
      @show-tab="onShowWindowTab"
      @update:density="onDensity"
      @update:zoom="onZoomSelect"
      @open-recent="onOpenRecent"
    />
    <aside v-if="center.activeRun.value?.commandRecovery" class="run-command-recovery" role="status" data-test="run-command-recovery">
      <span>{{ t(`gui.designer.top.run_command_recovery.${center.activeRun.value?.commandRecovery?.key}`) }}</span>
      <button type="button" :disabled="!!center.activeRun.value?.action" @click="center.activeRun.value?.commandRecovery?.retry()">{{ t('gui.designer.top.run_command_recovery.retry') }}</button>
      <button v-if="center.activeRun.value?.commandRecovery?.voidPrevious" type="button" :disabled="!!center.activeRun.value?.action" @click="center.activeRun.value?.commandRecovery?.voidPrevious?.()">{{ t('gui.designer.top.run_command_recovery.void') }}</button>
      <button v-if="center.activeRun.value?.commandRecovery?.discardCorrupt" type="button" :disabled="!!center.activeRun.value?.action" @click="discardCorruptRunCommand">{{ t('gui.designer.top.run_command_recovery.discard') }}</button>
    </aside>
    <!-- The Body stays mounted but unseen until the saved Dock sizes
         are read (or the read failed / took too long), so it is never drawn at the default sizes first. -->
    <!-- Explain work-action restrictions only with an open Flow; opening a project is a read operation. -->
    <PermissionNote v-if="hasWorkTarget" :project-id="projectId" :actions="PERMISSION_NOTE_ACTIONS" />
    <DesignerBody
      :class="{ 'is-awaiting-sizes': !sizesReady }"
      :left-width="leftColumnWidth(layout)"
      :right-width="rightColumnWidth(layout)"
      :left-resizable="!leftFolded(layout)"
      :right-resizable="!rightFolded(layout)"
      :fit-keep="fitKeep"
      @resize-left="onResizeLeft"
      @resize-right="onResizeRight"
      @resize-end="saveSizes"
    >
      <template #left>
        <DesignerLeftDock
          :project-id="projectId"
          :active-flow="activeFlowRef"
          :mode="shownLeft"
          :modes="leftModes"
          :collapsed="leftFolded(layout)"
          :unselected="!hasWorkTarget"
          :explorer-request="explorerRequest"
          :explorer-root-refresh="explorerRootRefresh"
          :refresh-token="explorerRefreshToken"
          :restore-error="restoreError"
          @update:mode="layout.activeLeftMode = $event"
          @collapse="layout.leftCollapsed = true"
          @expand="layout.leftCollapsed = false"
          @activate-flow="onActivateFlow"
          @update:selection="explorerSelection = $event"
          @update:expanded="explorerExpanded = $event"
        />
      </template>
      <template #center>
        <DesignerCenterColumn
          :center="center"
          :bottom-height="layout.bottomHeight"
          :placing="selectedPalette !== null"
          :move-step="moveStep"
          @canvas-place="onCanvasPlace"
          @cancel-placement="selectedPalette = null"
          :unselected="!hasWorkTarget"
          @resize-bottom="onResizeBottom"
          @resize-end="saveSizes"
          @show-tool="onShowWindowTab"
        />
      </template>
      <template #right>
        <DesignerRightDock
          :project-id="projectId"
          :active-flow="activeFlowRef"
          :tool="shownRight"
          :tools="rightTools"
          :collapsed="rightFolded(layout)"
          :unselected="!hasWorkTarget"
          :selected-palette-id="selectedPalette?.itemId ?? null"
          :source-locked="sourceLocked"
          :flow-running="flowRunning"
          :kind-choice="chatKindChoice"
          :file-refresh-token="fileRefreshToken"
          @update:tool="layout.activeRightTool = $event"
          @reveal="layout.rightCollapsed = false; layout.activeRightTool = $event"
          @palette-select="selectedPalette = $event"
          @palette-drag-start="selectedPalette = null"
        />
      </template>
    </DesignerBody>
    <DesignerTaskbar :has-flow="hasWorkTarget" @pin="onTaskbarPin" />

    <!-- F150 작업 C: the four dialogs are on dialogProject (their 「프로젝트」 field), not only the active tab's. -->
    <DesignerOpenDialog
      :open="dialog === 'group-open'"
      kind="group"
      :project-id="dialogProject ?? projectId"
      @update:project-id="onDialogProject"
      @close="dialog = null"
      @open-group="onGroupChosen"
    />
    <DesignerOpenDialog
      :open="dialog === 'flow-open'"
      kind="flow"
      :project-id="dialogProject ?? projectId"
      @update:project-id="onDialogProject"
      @close="dialog = null"
      @open-flow="onFlowChosen"
    />
    <DesignerGroupCreateDialog :open="dialog === 'group-new'" :project-id="dialogProject ?? projectId"
      @update:project-id="onDialogProject" @close="dialog = null" @created="onGroupCreated" />
    <DesignerFlowCreateDialog
      :open="dialog === 'flow-new'"
      :project-id="dialogProject ?? projectId"
      :group-id="flowCreateGroup ?? flowCreateGroupId"
      with-requirement
      @update:project-id="onDialogProject"
      @close="dialog = null"
      @created="onFlowCreated"
    />
    <FlowBaseBranchDialog :open="flowBaseTarget !== null" :project-id="flowBaseTarget?.projectId ?? projectId"
      :group-id="flowBaseTarget?.flowId ?? null" @close="flowBaseTarget = null" @saved="refreshExplorerFor(flowBaseTarget?.projectId ?? projectId)" />
    <!-- F160-3: File › 환경설정… (and the taskbar card, F160-4) open this one window. -->
    <PreferencesWindow />
    <AiRoleSetupModeless :data="aiSetup.state.data" :saving="aiSetup.state.saving" :error="aiSetup.state.error" @close="aiSetup.cancel" @save="aiSetup.save" />
    <!-- the run result windows — the 1st only for a command that ended completed or failed. -->
    <!-- both name the result's own Flow (runResultFlowName), not the active tab's. -->
    <RunResultWindow :key="`result-${runResult.state.seq}`" :result="runResult.state.result" :open="runResult.state.resultOpen" :flow-name="runResultFlowName" @close="runResult.closeResult" @detail="runResult.openDetail" />
    <RunResultDetailWindow :key="`detail-${runResult.state.seq}`" :result="runResult.state.result" :open="runResult.state.detailOpen" :flow-name="runResultFlowName" @close="runResult.closeDetail" />
    <DesignerContextMenu :host="contextMenu.host" @request="contextMenu.run" />
    <component :is="contextMenu.dialogs" v-if="contextMenu.actions" :actions="contextMenu.actions" />
    <!-- v02test.0083: the toolbar's and the Flow row menu's Archive ask once for a Flow that is not completed. -->
    <ConfirmDialog :open="archiveConfirmFlowId !== null" :title="t('gui.designer.archive.confirm_title')"
      :message="t('gui.designer.archive.confirm_incomplete')" :confirm-label="t('gui.designer.archive.action')"
      :cancel-label="t('gui.designer.archive.cancel')" icon="alert" data-test="designer-archive-confirm"
      @confirm="confirmArchive" @cancel="archiveConfirmFlowId = null" />
    <ConfirmDialog :open="discardConfirmOpen" :title="t('gui.designer.top.run_command_recovery.discard')"
      :message="t('gui.designer.top.run_command_recovery.discard_warning')" :confirm-label="t('gui.designer.top.run_command_recovery.discard')"
      :cancel-label="t('gui.common.cancel')" danger
      @confirm="confirmDiscardCorrupt" @cancel="cancelDiscardCorrupt" />
    <ToastHost :toasts="shownToasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </div>
</template>

<script setup lang="ts">
// State owned here (0003-D §3.8): the layout state (designerLayout.ts) and the Designer Center
// session (center/designerCenterSession.ts), which this Shell only creates
// and keeps for its own lifetime. Open Flow tabs, the active Flow, Graphs, Selection and
// Viewport all live in that session; the Shell feeds it the current Project and the Project
// Explorer's Flow activation, and hands its active FlowRef to the left Dock and the right Tool
// Panel, so the Project Explorer mark, the File Explorer target, the Conversation / Git scope
// and the active tab are one and the same value.
// Project / Group / Flow / file data stays with the Explorers and features/project; the Shell
// calls no API. It reads the current Project id once and hands the same value to both
// Explorers and the right Tool Panel, so they always look at one Project.
//
// File Explorer intents (select / open / open-diff / context) are intentionally not handled
// yet — their targets (Viewer, Modeless Window) do not exist (0003-D DEFERRED).
//
// the top band's state (top/designerTop.ts: run button state, layout
// density) is owned here next to the layout. Of the top commands the Shell handles those whose
// target already exists: the Window menu shows / hides the left and right Docks and moves to
// their tabs through the same layout fields the Docks use, and the run buttons switch to
// ■ 중지 and back. Edit, run execution, Canvas zoom, search, Inspector / Minimap display,
// help, notifications, AI, settings, user are left to later Feature groups (0001-R §8).
//
// work target. The Project context (the current Project id) is not a
// selection (0039 0001-R §4), so entering the Designer leaves it without a work target: the
// Project Explorer shows the tree with nothing chosen, and every other area shows the confirmed
// initial-state design (15-designer-shell-initial-state-v7) — Toolbar and target-bound menu
// items unavailable, an empty Center frame, the Inspector frame only, the Minimap, the right
// Tool Panel and the left navigation chrome dimmed.
// only an open Flow is the work target. A plain click in the Explorer is a
// selection, not an opening (click = select, Flow double-click / Enter = select + open), so it
// leaves the Designer unselected. Closing the last tab or changing the Project (which clears the
// Center) returns the Designer to the unselected state.
//
// flowgate.v02.0040 — the Project Dialog's "열기" raises a one-shot explicit-open signal in the
// store. The Project Explorer takes it on entry; whatever it did not take is dropped once this
// Shell is mounted, so the signal never outlives the entry it was raised for.
//
// the File menu (useDesignerFileMenu.ts): every item reaches the product function that already exists.
//
// (CH contracts C / D) — alignment / layout acts on the open Flow's cards through the
// Center session: the six alignment / two equal distribution commands arrange its selected cards and auto-layout lays every
// movable card out by the server's auto placement rules, only when that command is chosen. Each is one entry
// of the Flow's undo / redo, as a card drag is.
// direction commands and a notice when candidate validation rejects a layout.
//
// the run buttons, the band, the zoom / density and the Window menu state: useDesignerTopBand.ts.
//
// the Center Diff the Shell owned and the Workspace drew over the Flow
// tabs and Canvas. the earlier change the earlier implementation moved it into the Git part's own modeless (`Diff` tab, the earlier implementation): the Shell
// no longer receives a Git diff intent and the Center never shows one.
//
// (D 2 step-A) — the Designer context menu: one host for the whole Designer and the
// connectors of the project tree, File Explorer, Flow tabs, Canvas and Palette cards (contextMenu/attach). A right
// click only reads state; a chosen command is checked again and runs through the path that already exists here —
// New Group = File › New Group, 새 플로우 = the New Flow dialog with the right-clicked Group given explicitly (the Explorer
// selection and the menu's default Group stay as they are), 전체 선택 = Edit › 전체 선택, 카드 추가 (Palette card) = the
// Palette selection the next Canvas click places. The Center session's commands are the connectors' own.
//
// the context menu's 11 existing server commands run through the
// features/project store (the v0.1 contracts; no new API): Group / Flow Rename, Flow Delete = the existing dispose (DC),
// and the open Flow worktree's New folder / 새 파일 / 다운로드 / 업로드 / 삭제 / Review changes (with the project Base read from the
// project's Git status). After a success the existing refresh paths show it: the Project Explorer re-reads its tree
// (refreshToken), the recent lists keep the new name (a disposed Flow leaves them), an open tab takes the new name
// through the Center's open path (the active tab stays), a disposed Flow's tab closes through the Center's close, and
// the File Explorer re-reads (its refreshToken). A refusal changes nothing; the window shows it.
//
// (NR the earlier change, Q #510 E-1) — an F5 brings the working screen back: useDesignerRestore.ts.
import PermissionNote from '@/components/ui/PermissionNote.vue'
import { useCapabilities } from '@shared/permissions/capabilities'
import { denialLines } from '@shared/permissions/denial'
import { isCompletedNoop, type AckRun } from '../center/run/completedCommandAck'
import { AiRoleSetupModeless } from '@/features/ai'
import { RunResultDetailWindow, RunResultWindow } from '@/features/ai'
import { computed, onBeforeUnmount, onMounted, provide, reactive, ref, shallowRef, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import DesignerTaskbar from './DesignerTaskbar.vue'
import type { TaskbarPin } from './taskbarIcons'
import { useProjectStore } from '@/features/project'
import ToastHost from '../../../components/ui/ToastHost.vue'
import ConfirmDialog from '../../../components/ui/ConfirmDialog.vue'
import { copyToClipboard } from '@/core/interaction/clipboard'
import type { ArrangeKind } from '../center/designerCenterSession'
import DesignerFlowCreateDialog from '../fileMenu/DesignerFlowCreateDialog.vue'
import FlowBaseBranchDialog from '../fileMenu/FlowBaseBranchDialog.vue'
import DesignerGroupCreateDialog from '../fileMenu/DesignerGroupCreateDialog.vue'
import DesignerOpenDialog from '../fileMenu/DesignerOpenDialog.vue'
import { PALETTE_DRAG_MIME, type PaletteItemDefinition } from '@/features/palette/paletteCatalog'
import DesignerContextMenu from '../contextMenu/DesignerContextMenu.vue'
import { useDesignerContextMenu, type DesignerMenuServerDeps, type MenuActionResult } from '../contextMenu/attach/designerMenuConnector'
import type { ExplorerSelection } from '@/features/project/explorer/projectExplorerTree'
import {
  DESIGNER_ARRANGE_GROUPS,
  arrangeSelectionMinimum,
  autoLayoutDirectionOf,
  createDesignerTopState,
  densityFromStart,
  type DesignerDensity,
  isMenuCommandEnabled,
  nextRunPhase,
  type DesignerArrangeCommand,
  type DesignerTopCommand,
  type DesignerWindowState,
  type DesignerWindowTab,
} from '../top/designerTop'
import DesignerBody from './DesignerBody.vue'
import DesignerCenterColumn from './DesignerCenterColumn.vue'
import DesignerLeftDock from './DesignerLeftDock.vue'
import DesignerRightDock from './DesignerRightDock.vue'
import DesignerTop from './DesignerTop.vue'
import FlowAttachmentHost from '@/features/flowAttachments/FlowAttachmentHost.vue'
import FlowTerminalHost from '../flowTerminal/FlowTerminalHost.vue'
import {
  createDesignerLayout, leftColumnWidth, leftFolded, rightColumnWidth, rightFolded,
  shownLeftMode, visibleLeftModes,
} from './designerLayout'
import { dockedTools, focusFloatingTool, openFile, shownDockTab, shownDockTool } from './rightDockTools'
import { useDockSizes } from './useDockSizes'
import { useShellCenter } from './useShellCenter'
import { useChatKindChoice } from '../inspector/features/kindSwitch/useChatKindChoice'
import { useDesignerTopBand } from './useDesignerTopBand'
import { useShellToasts, v01RunErrorKey } from './useShellToasts'
import { useRunResults } from './useRunResults'
import { useDesignerFileMenu, type FileMenuDialog } from './useDesignerFileMenu'
import { useDesignerRestore } from './useDesignerRestore'
import { useFlowArchive } from './useFlowArchive'
import { useTargetProject } from './useTargetProject'
import PreferencesWindow from '@/features/settings/preferences/PreferencesWindow.vue'
import { openPreferencesWindow } from '@/features/settings/preferences/preferencesWindow'
import { loadFontScale } from '@/features/settings/preferences/fontScaleSettings'
import { hiddenTabs, loadDesignerView, startDensity, startDensityChangeCount, startDensityRead } from '@/features/settings/preferences/designerViewSettings'
import { loadRightDockSettings, reloadRightDockSettings } from '@/features/settings/preferences/rightDockSettings'
import { enterDesignerFontScale, uiZoom, zoomStyle } from '@/core/display/fontScale'

const emit = defineEmits<{
  /** File › Designer 닫기: the App Shell leaves the Designer (this Shell owns no router). */
  'close-designer': []
}>()

const projectStore = useProjectStore()
const { t } = useI18n()

const layout = reactive(createDesignerLayout())

// F160-3: the Designer font size. 전체 counts only while a Designer is on screen; the saved values are read on entry.
const leaveFontScale = enterDesignerFontScale()
const shellZoomStyle = computed(() => zoomStyle(uiZoom.value))
onMounted(() => { void loadFontScale() })
onBeforeUnmount(leaveFontScale)

// F160-4: the tabs turned off in Preferences › 탭 보이기. A Dock draws only its tabs still on; with every tab of a Dock off the
// Dock is folded (layout.leftTabsOff / rightTabsOff) — `layout.leftCollapsed` / `activeLeftMode` etc. keep the person's own
// choice, so turning a tab on again puts it back in its place.
// F163-4: the right Dock's tabs are the open tools not out in a window, in the person's tab order (rightDockTools.ts); the
// tab shown is the chosen one, or the first tab left when that one is closed or out in a window.
const leftModes = computed(() => visibleLeftModes(hiddenTabs))
const rightTools = computed(() => dockedTools())
const shownLeft = computed(() => shownLeftMode(layout.activeLeftMode, hiddenTabs))
const shownRight = computed(() => shownDockTool(layout.activeRightTool))
watchEffect(() => {
  layout.leftTabsOff = leftModes.value.length === 0
  layout.rightTabsOff = rightTools.value.length === 0
})
const { sizesReady, fitKeep, saveSizes, onResizeLeft, onResizeRight, onResizeBottom, resetWindowLayout } = useDockSizes(layout)

// F160-4: the Designer starts in the density saved in Preferences › 배치 밀도 (normal until chosen). The saved value is read
// on entry. The first successful read after the Shell opened — the opening read, or a later retry when that one failed —
// puts the density it found on the screen, once, and only when the person has not picked a density (View menu, Toolbar)
// meanwhile: a pick is told by the pick itself (`onDensity`), not by comparing values, so picking the opening density
// again counts. A change of the start density in Preferences waits for the next opening: once the person has made one
// since the Shell opened, the read answer is not used at all — checked when the answer is applied, not when the read was
// sent, because a read sent earlier can still be answered after the server took that change and then holds it (the
// answer alone cannot tell the stored choice from the new pick). The value on the Preferences screen is never copied
// here. The current density (View menu, Toolbar) is still never saved.
const top = reactive(createDesignerTopState(densityFromStart(startDensity.value)))
const startChangesAtOpening = startDensityChangeCount()
let densityPicked = false
const stopStartRead = watch(() => startDensityRead.reads, () => {
  const read = startDensityRead.value
  if (read === null) return
  stopStartRead()
  if (!densityPicked && startDensityChangeCount() === startChangesAtOpening) top.density = densityFromStart(read)
})
onMounted(() => { void loadDesignerView() })
// F163-5: the right Dock's tab order and floating tools are read on entry (rightDockSettings.ts saves every change); another
// person logging in on this screen gets their own (the same moment as the Dock sizes, useDockSizes).
onMounted(() => { void loadRightDockSettings() })
watch(() => projectStore.designerSessionOwner, (owner, before) => {
  if (owner && before && owner !== before) void reloadRightDockSettings()
})
const { aiSetup, center, projectId } = useShellCenter()
// The actions whose buttons the PermissionNote explains (design 0004-D 6.3: edit, run, approve, Git).
// The server's "no" for [실행] in this project (null: allowed, or not answered yet); its sentence is the buttons' tooltip.
const projectCaps = useCapabilities(projectId)
const runRefusal = computed(() => projectCaps.refusal('project.run'))
const runRefusalText = computed(() => runRefusal.value
  ? denialLines([{ action: 'project.run', decision: runRefusal.value }], projectCaps.role.value, (key, params) => t(key, params ?? {})).join(' ')
  : '')
const PERMISSION_NOTE_ACTIONS = ['project.document.update', 'project.run', 'project.document.approve', 'project.git.write', 'project.git.merge'] as const
const notificationsOpen = ref(false)
const notificationProject = computed(() => projectId.value ? explorerProject(projectId.value) : null)
watch([projectId, () => projectStore.designerSessionOwner], () => { notificationsOpen.value = false }, { flush: 'sync' })

// The Project Explorer's Flow id is the v0.1 group id, which is exactly FlowRef.groupId of
// the File Explorer — no lookup or conversion needed.
const activeFlowRef = center.activeFlowRef
// the Flow attachment windows; the host also owns the full-screen file drop.
const attachmentHost = ref<InstanceType<typeof FlowAttachmentHost> | null>(null)
// 0078: the Flow terminal windows.
const terminalHost = ref<InstanceType<typeof FlowTerminalHost> | null>(null)
// 0078 · 0015-T A: 모달리스 ↔ 디자이너. A terminal can fill the whole Designer area under the Flow tab strip (the Canvas
// and the bottom Inspector · Minimap places). The Center column gives that place and shows it through this bridge
// (it injects the same key and imports nothing of the terminal).
const terminalFillTarget = shallowRef<HTMLElement | null>(null)
provide(Symbol.for('flowgate.designer.terminalFill'), {
  active: (flowId: string | null) => terminalHost.value?.designerActive(flowId) ?? false,
  setTarget: (el: HTMLElement | null) => { terminalFillTarget.value = el },
})

const hasWorkTarget = computed(() => activeFlowRef.value !== null)

// flowgate.v02test.0157 F157-4: the chat's card kind choice row (📄요구사항 · 🐞버그 · 그대로) is decided by the Inspector
// badge's rule on the open Canvas's view of the card's Flow, and a switch reads that Canvas again — the Shell is the one
// part that knows both the Center session and the Conversation.
const chatKindChoice = useChatKindChoice({
  flow: (flowId) => {
    const load = center.state.graphs[flowId]
    if (load?.status !== 'ready') return null
    return { ownership: load.graph.ownership ?? null, viewMode: load.graph.viewMode ?? null, archived: center.isFlowReadOnly(flowId) }
  },
  refresh: (flowId, originClientId) => (originClientId ? center.refreshFlow(flowId, { originClientId }) : center.refreshFlow(flowId)),
})

const selectedPalette = ref<PaletteItemDefinition | null>(null)

function onCanvasPlace(flowId: string, x: number, y: number) {
  const definition = selectedPalette.value
  if (!definition) return
  const transfer = { getData: (type: string) => type === PALETTE_DRAG_MIME ? JSON.stringify(definition) : '' }
  if (center.dropOnCanvas(flowId, transfer, x, y)) selectedPalette.value = null
}

watch(() => center.state.activeFlowId, () => { selectedPalette.value = null })

const { toasts, shownToasts, dismissToast, tellRunWait, menuToast, pushToast } = useShellToasts(center, projectId)
const { runResult, runResultFlowName, discardCorruptRunCommand, discardConfirmOpen, confirmDiscardCorrupt, cancelDiscardCorrupt } = useRunResults({ center, projectId, toasts, tellRunWait })
watch([() => center.state.activeFlowId, projectId, () => projectStore.designerSessionOwner], () => aiSetup.cancel(), { flush: 'sync' })
onBeforeUnmount(() => aiSetup.cancel())

// The run buttons' UI state belongs to a target; it does not outlive it.
watch(hasWorkTarget, (has) => {
  if (!has) {
    top.runPhase = 'idle'
    selectedPalette.value = null
  }
})

// F148-2: opening another Project keeps every tab; the store's active Project follows the active tab.
const followActiveTab = (id: string | null): boolean => {
  const active = center.activeProjectId.value
  if (active === null || active === id || !projectStore.openProjectIds.includes(active)) return false
  projectStore.activateProject(active)
  return true
}
watch(() => projectStore.currentProjectId, (id) => {
  if (!followActiveTab(id)) center.setProject(id)
}, { immediate: true })
watch(center.activeProjectId, () => { followActiveTab(projectStore.currentProjectId) })
// F148-2: a newly opened tab's Project joins the open list.
watch(() => [...new Set(center.state.tabs.map((tab) => tab.projectId))], (pids, previous) => {
  for (const pid of pids) if (!previous?.includes(pid)) projectStore.addOpenProject(pid)
}, { flush: 'sync', immediate: true })
// F148-2: a Project taken out of the open list closes its tabs.
watch(() => projectStore.openProjectIds, (ids) => {
  for (const pid of new Set(center.state.tabs.map((tab) => tab.projectId))) {
    if (!ids.includes(pid)) center.closeProjectTabs(pid)
  }
})

onMounted(() => {
  projectStore.takeExplicitOpen()
  // the F5 restore, else the screen is saved from here on.
  restore.begin()
})

// send pending Canvas saves and close the Canvas change stream with the Shell.
// a waiting restore ends with the Shell; the snapshot stays for the next entry.
onBeforeUnmount(() => {
  restore.endRestore()
  center.dispose()
})

// --- File menu ---------------------------------------------------------------

const dialog = ref<FileMenuDialog>(null)
const flowBaseTarget = ref<{ projectId: string; flowId: string } | null>(null)
watch(projectId, () => { flowBaseTarget.value = null }, { flush: 'sync' })

// The Project Explorer's current selection, kept for Group Close (which Group to fold) and for the
// default Group of New Flow. It is not a work target (0042): nothing here activates on it.
const explorerSelection = ref<ExplorerSelection>(null)
// F150: the target Project rule (row → Explorer selection → active tab), one function for every menu.
const { targetProjectId, rememberRow } = useTargetProject({ projectId, explorerSelection })
// The open Groups the Project Explorer reports (update:expanded); the F5 restore keeps them.
const explorerExpanded = ref<readonly string[]>([])

const {
  runPhase, runBand, flowActivity, sourceLocked, flowRunning, zoom, windowState, onTogglePanel, onShowTab, menuTargets, onZoomSelect, onDensity: pickDensity, moveStep,
} = useDesignerTopBand({ center, top, layout, projectId, hasWorkTarget, explorerSelection, runRefusal })

// F163-4: the Window menu and the Host's `show-tool` follow the right tools' places (rightDockTools.ts). A tool out in a
// window is restored and raised instead of choosing a tab the Dock no longer has; a tab is opened as before. The menu's
// mark is on the tab the Dock really shows (`shownDockTool`), never on a tool out in a window. With no work target the Dock
// shows the File tab when it is one (DesignerRightDock `shownTool`).
// F163-5: the menu's 파일 row is the right Dock's File tool now (the left Dock no longer has a File mode): it opens it in its
// last place like the [파일] button, or brings it forward. Its row is never unavailable — the File tool is not in
// 「탭 보이기」 (`designer_tab_hidden_file` is not used on screen) — and its mark is on while the File tool is the tab shown.
function onShowWindowTab(tab: DesignerWindowTab) {
  if (tab === 'file') { openFile(); return }
  if (tab !== 'project' && focusFloatingTool(tab)) return
  onShowTab(tab)
}
const menuWindowState = computed<DesignerWindowState>(() => {
  const right = !hasWorkTarget.value && rightTools.value.includes('file') ? 'file' : shownDockTab(layout.activeRightTool)
  const activeTabs: DesignerWindowTab[] = []
  if (!hiddenTabs[shownLeft.value] && shownLeft.value !== 'file') activeTabs.push(shownLeft.value)
  if (right) activeTabs.push(right)
  return { ...windowState.value, activeTabs, hiddenTabs: (windowState.value.hiddenTabs ?? []).filter((tab) => tab !== 'file') }
})

// F160-4: a density the person picks (View menu, Toolbar) is theirs from then on: the saved start density no longer applies.
function onDensity(level: DesignerDensity) {
  densityPicked = true
  stopStartRead()
  pickDensity(level)
}

// Bumped after a Group / Flow was created so the Explorer re-reads the tree it shows.
const explorerRefreshToken = ref(0)
// bumped after a context menu command changed the open Flow's worktree (the File Explorer re-reads).
const fileRefreshToken = ref(0)

const {
  recent, explorerRequest, explorerRootRefresh, refreshExplorerRoot, refreshExplorerFor, requestExplorer, explorerProject,
  flowCreateGroupId, flowCreateGroup, dialogProject, openFileDialog, onDialogProject,
  onActivateFlow, onGroupChosen, onFlowChosen, onGroupCreated, onFlowCreated, onOpenRecent,
  explorerGroup, groupModuleName, followRenamedFlowTabs, renameFlowTab,
} = useDesignerFileMenu({ center, layout, projectId, activeFlowRef, explorerSelection, dialog, explorerRefreshToken })
// F150 작업 C: a row a request selects with its Project (created a moment ago, not in a tree yet) keeps that Project.
watch(explorerRequest, (request) => {
  if (request?.select && request.projectId) rememberRow(request.select.id, request.projectId)
}, { flush: 'sync' })

// The taskbar's pinned buttons run the same paths as the toolbar; [Open project] opens the project list as a floating
// window (File › Open project keeps the modal dialog).
function onTaskbarPin(pin: TaskbarPin) {
  if (pin === 'project') projectStore.openDialog({ window: true })
  else if (pin === 'attachments') onTopCommand('view.attachments')
  else if (pin === 'terminal') onTopCommand('view.terminal')
  else if (pin === 'files') onTopCommand('view.files')
}

function onTopCommand(command: DesignerTopCommand) {
  if (command === 'view.attachments') { void attachmentHost.value?.open(); return }
  if (command === 'view.terminal') { void terminalHost.value?.open(); return }
  // F163-5: [파일] — anyone's while a Flow is open. Already open: its window is restored and raised, or its tab is chosen
  // and the right Dock unfolded (rightDockTools `focusTool` → DesignerRightDock → `reveal`).
  if (command === 'view.files') { if (hasWorkTarget.value) openFile(); return }
  if (command === 'header.notifications') {
    notificationsOpen.value = !notificationsOpen.value
    return
  }
  // The parts disable what has no target; this is the same rule for a command that still arrives.
  if (!isMenuCommandEnabled(command, runPhase.value, menuTargets.value)) return
  // alignment / equal distribution of the open Flow's selected cards (the command names the kind).
  if (arrangeSelectionMinimum(command) !== null) {
    const flowId = center.state.activeFlowId
    if (flowId !== null) center.arrangeNodes(flowId, command.slice('edit.'.length) as ArrangeKind)
    return
  }
  switch (command) {
    case 'project.new':
      projectStore.openDialog({ create: true })
      return
    case 'project.open':
      projectStore.openDialog()
      return
    case 'project.close': {
      // F150: the Project of the row selected in the Explorer, else the active tab's.
      const tabProjectIds = center.state.tabs.map((tab) => tab.projectId)
      const target = targetProjectId()
      if (target) projectStore.closeProject(target, tabProjectIds)
      else projectStore.closeCurrentProject(tabProjectIds)
      projectStore.clearDesignerSession()
      return
    }
    // F150 작업 C: the dialogs open on the target Project (Explorer selection → active tab).
    case 'group.new':
      openFileDialog('group-new', targetProjectId())
      return
    case 'group.open':
      openFileDialog('group-open', targetProjectId())
      return
    case 'group.close': {
      const selected = explorerSelection.value
      if (selected?.kind === 'group') requestExplorer({ select: null, collapse: [selected.id] })
      return
    }
    case 'flow.new':
      openFileDialog('flow-new', targetProjectId())
      return
    case 'flow.open':
      openFileDialog('flow-open', targetProjectId())
      return
    case 'flow.close': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.closeFlow(flowId)
      return
    }
    case 'window.reset-layout':
      resetWindowLayout()
      return
    case 'designer.preferences':
      openPreferencesWindow()
      return
    case 'designer.close':
      // an explicit close is not an F5 — the snapshot goes, and neither a waiting restore nor
      // a later change of this Shell writes it again.
      restore.close()
      projectStore.clearDesignerSession()
      emit('close-designer')
      return
    // flowgate.v02.0045 TR0020 rev2: 되돌리기 / 검증 act on the open Flow's edited structure, and
    // 실행 takes that structure — it is confirmed first and the run starts only if that succeeds.
    case 'edit.undo': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.undoEdit(flowId)
      return
    }
    // flowgate.v02.0059 T#2: 다시 실행 (Redo of an undone edit) — not the Run menu's 재실행 (run.rerun).
    case 'edit.redo': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.redoEdit(flowId)
      return
    }
    // F154-7: 잘라내기 / 복사 / 삭제 on the open Flow's selected cards, 붙여넣기 of the copied ones (the Canvas menu's paths).
    case 'edit.cut':
    case 'edit.copy':
    case 'edit.delete': {
      const flowId = center.state.activeFlowId
      const ids = center.activeView.value?.selectedNodeIds ?? []
      if (flowId === null || !ids.length) return
      if (command === 'edit.copy') center.copyNodes(flowId, ids)
      else if (command === 'edit.cut') center.cutNodes(flowId, ids)
      else center.removeNodes(flowId, ids)
      return
    }
    case 'edit.paste': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.pasteNodes(flowId)
      return
    }
    // flowgate.v02.0059 T#1 (0011-CH contract A): [선택] toggles the Center session's selection mode;
    // the Edit menu's 전체 선택 selects every card of the open Flow in that mode (same Selection).
    case 'edit.select-mode':
      center.setSelectMode(!center.selectMode.value)
      return
    case 'edit.select-all': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.selectAll(flowId)
      return
    }
    // auto-layout of the open Flow (one undo entry). the earlier implementation: the density has no part in it.
    // flowgate.v02.0068 T#2: horizontal / 세로 자동정렬 — the direction goes with the command only (spacing scale 1).
    case 'edit.auto-layout-horizontal':
    case 'edit.auto-layout-vertical': {
      const flowId = center.state.activeFlowId
      const direction = autoLayoutDirectionOf(command)
      if (flowId !== null && direction !== null) center.autoLayout(flowId, direction)
      return
    }
    // the Toolbar and the View menu emit the same command; the Canvas of the
    // open Flow does the fit / zoom and reports its Viewport, which the Toolbar's zoom value follows.
    case 'view.fit':
    case 'view.zoom-in':
    case 'view.zoom-out':
    case 'view.zoom-reset': {
      const flowId = center.state.activeFlowId
      if (flowId === null) return
      if (command === 'view.fit') center.requestView(flowId, { kind: 'fit' })
      else if (command === 'view.zoom-in') center.requestView(flowId, { kind: 'zoom-in' })
      else if (command === 'view.zoom-out') center.requestView(flowId, { kind: 'zoom-out' })
      else center.requestView(flowId, { kind: 'zoom-to', zoom: 1 })
      return
    }
    case 'run.validate': {
      const flowId = center.state.activeFlowId
      if (flowId !== null && center.activeCanValidate.value) void center.validateDraft(flowId)
      return
    }
    case 'run.next':
    case 'run.all': {
      const flowId = center.state.activeFlowId
      if (flowId === null) return
      // a v0.1 Flow runs its work documents through the same two commands.
      if (center.isV01Flow(flowId)) {
        void center.runV01(flowId, command === 'run.next' ? 'next' : 'all').then((outcome) => {
          const key = v01RunErrorKey(outcome)
          if (key !== null) menuToast(() => t(key), 'danger')
        })
        return
      }
      // one step / full command on the server (the session confirms an idle Flow's draft first).
      if (center.canRun) {
        // a command the server took is watched for its result (the run as known before it).
        const known = center.runStatus(flowId).run
        const before = known ? { runId: known.runId, status: known.status, lastEventSeq: known.lastEventSeq } : null
        const beforeAck: AckRun | null = known ? { runId: known.runId, status: known.status, idleReason: known.idleReason ?? null, revisionNo: known.revisionNo ?? null } : null
        void center.runFlow(flowId, command === 'run.next' ? 'next' : 'all').then((taken) => {
          // (D7): a command a completed run only acknowledged says so, once, in this command's answer.
          const after = center.runStatus(flowId).run
          if (isCompletedNoop(beforeAck, after ? { runId: after.runId, status: after.status, idleReason: after.idleReason ?? null, revisionNo: after.revisionNo ?? null } : null, taken)) {
            pushToast('done-ack', () => t('gui.designer.top.run_completed_ack'), 'info', 6000)
          }
          if (!taken || center.state.runs[flowId]?.run?.command) return
          runResult.arm(flowId, before)
          runResult.observe(flowId, center.runStatus(flowId).run)
        })
        return
      }
      const start = (go: boolean) => {
        if (go && top.runPhase === 'idle') top.runPhase = nextRunPhase(top.runPhase, command)
      }
      const ready = center.prepareRun(flowId)
      if (typeof ready === 'boolean') start(ready)
      else void ready.then(start)
      return
    }
    // flowgate.v02.0061 T#14: 일시정지 / 재개 / 중지 — one server call each (T#2 /pause, /resume, T#7 /stop).
    case 'run.pause':
    case 'run.resume':
    case 'run.stop': {
      const flowId = center.state.activeFlowId
      if (flowId !== null && center.canRun) {
        if (command === 'run.pause') void center.pauseRun(flowId)
        else if (command === 'run.resume') void center.resumeRun(flowId)
        else void center.stopRun(flowId)
      } else top.runPhase = nextRunPhase(top.runPhase, command)
      return
    }
    default:
      top.runPhase = nextRunPhase(top.runPhase, command)
  }
}

const restore = useDesignerRestore({ center, layout, projectId, explorerSelection, explorerExpanded, runResult, requestExplorer, menuToast })
const restoreError = restore.restoreError

const {
  archiveState, archiveRunActive, archiveRunActiveFor, archiveReason, archiveConfirmFlowId,
  changeArchive, archiveFlow, confirmArchive, archiveActiveFlow,
} = useFlowArchive({ center, projectId, runPhase, explorerRefreshToken, refreshExplorerRoot, menuToast, renameFlowTab })

// the Designer context menu and what its commands run through (see the head comment).
// its alignment · layout / alignment are this Edit menu's alignment / layout — the same commands, rule and path.
// the 2-B server paths (see the head comment). Each answers a result; a refusal is the store's.
async function attempt<T>(work: () => Promise<T>): Promise<MenuActionResult<T>> {
  try {
    return { ok: true, value: await work() }
  } catch (error) {
    return { ok: false, refusal: projectStore.sourceRefusal(error) }
  }
}

/**
 * v02gui.0027: a Group's display-only archive / restore through the store (which drops the Project's cached trees); the
 * Explorer re-reads at once, other screens follow the server's group_view_refresh.
 */
async function changeGroupArchive(pid: string, groupId: string, archived: boolean): Promise<MenuActionResult> {
  const moduleName = groupModuleName(pid, groupId)
  if (!moduleName) return { ok: false, refusal: { reason: 'not_found', status: null, code: null } }
  const result = await attempt(() => projectStore.setGroupArchived(pid, moduleName, archived))
  if (!result.ok) return result
  refreshExplorerFor(pid)
  return { ok: true, value: undefined }
}

const menuServer: DesignerMenuServerDeps = {
  group: (pid, groupId) => {
    const group = explorerGroup(pid, groupId)
    // v02gui.0027: its archive state and the server's count of all its Flows (the Delete Group window reads both).
    return group ? {
      name: group.name, moduleName: group.moduleName, archived: !!group.archived,
      ...(typeof group.flowTotal === 'number' ? { flowTotal: group.flowTotal } : {}),
    } : null
  },
  flow: (pid, flowId) => explorerProject(pid)?.groups.flatMap((group) => group.flows).find((flow) => flow.id === flowId)?.name ?? null,
  renameGroup: async (pid, groupId, title, identifier) => {
    // F150-2: the cached tree, else the row id's key — a change in another Project may have dropped its cached tree.
    const moduleName = groupModuleName(pid, groupId)
    if (!moduleName) return { ok: false, refusal: { reason: 'not_found', status: null, code: null } }
    const result = await attempt(() => projectStore.renameGroup(pid, moduleName, title, identifier))
    if (result.ok) {
      projectStore.renameRecent('group', groupId, title)
      // v02gui.0012: an identifier change renamed the module key on the server — the Group node id
      // (`module:{project}:{identifier}`) and each Flow id. Recent lists and open tabs follow the new ids.
      const renamed = result.value.renamedGroups
      if (result.value.name !== result.value.previousName) {
        const newGroupId = groupId.endsWith(`:${result.value.previousName}`)
          ? `${groupId.slice(0, groupId.length - result.value.previousName.length)}${result.value.name}`
          : groupId
        projectStore.rekeyRecents(newGroupId !== groupId ? { [groupId]: newGroupId } : {}, renamed)
        followRenamedFlowTabs(pid, renamed)
      }
      refreshExplorerFor(pid)
    }
    return result.ok ? { ok: true, value: undefined } : result
  },
  archiveGroup: (pid, groupId) => changeGroupArchive(pid, groupId, true),
  // Restore Group has no window: a refusal is said in a note.
  restoreGroup: async (pid, groupId) => {
    const result = await changeGroupArchive(pid, groupId, false)
    if (!result.ok) menuToast(() => t('gui.designer.archive.group_restore_failed'), 'warning')
    return result
  },
  // v02gui.0027 (0008-T): an empty Group's delete. The Explorer re-reads at once and the Group leaves the recent list;
  // other screens follow the server's group_view_refresh (module_deleted). A refusal stays in the window.
  deleteGroup: async (pid, groupId) => {
    const moduleName = groupModuleName(pid, groupId)
    if (!moduleName) return { ok: false, refusal: { reason: 'not_found', status: null, code: null } }
    const result = await attempt(() => projectStore.deleteGroup(pid, moduleName))
    if (!result.ok) return result
    projectStore.forgetRecentGroup(groupId)
    refreshExplorerFor(pid)
    return { ok: true, value: undefined }
  },
  renameFlow: async (pid, _groupId, flowId, title) => {
    const result = await attempt(() => projectStore.renameFlow(pid, flowId, title))
    if (result.ok) {
      projectStore.renameRecent('flow', flowId, title)
      renameFlowTab(pid, flowId, title)
      refreshExplorerFor(pid)
    }
    return result
  },
  disposeFlow: async (pid, _groupId, flowId, reason) => {
    const result = await attempt(() => projectStore.disposeFlow(pid, flowId, reason))
    if (result.ok) {
      projectStore.forgetRecentFlow(flowId)
      // The disposed Flow's open tab and Canvas close through the Center's own close (its pending saves included).
      center.closeFlow(flowId)
      refreshExplorerFor(pid)
    }
    return result
  },
  createEntry: async (pid, flowId, kind, parentPath, name) => {
    const result = await attempt(() => projectStore.createSourceEntry(pid, flowId, kind, parentPath, name))
    if (result.ok) fileRefreshToken.value += 1
    return result
  },
  download: (pid, flowId, kind, path, fallbackName) => attempt(() => projectStore.downloadSourceEntry(pid, flowId, kind, path, fallbackName)),
  // Only a hint for the upload window: the tree read leaves out ignored and unreadable files (the window always asks).
  fileNames: (pid, flowId, path) => attempt(async () => {
    const tree = await projectStore.loadFlowFileTree(pid, flowId)
    const prefix = path ? `${path}/` : ''
    return tree.nodes
      .filter((node) => node.type === 'file' && node.path.startsWith(prefix) && !node.path.slice(prefix.length).includes('/'))
      .map((node) => node.name)
  }),
  upload: async (pid, flowId, targetPath, files) => {
    const result = await attempt(() => projectStore.uploadSourceFiles(pid, flowId, targetPath, files))
    if (result.ok) fileRefreshToken.value += 1
    return result
  },
  remove: async (pid, flowId, kind, path) => {
    const result = await attempt(() => projectStore.deleteSourceEntry(pid, flowId, kind, path))
    if (result.ok) fileRefreshToken.value += 1
    return result
  },
  // The comparison standard is the project Base (as the File Explorer's change list): read, sent, and checked in the answer.
  fileDiff: async (pid, flowId, path) => {
    let base: string | null = null
    try {
      base = (await projectStore.loadProjectGitStatus(pid))?.baseBranch ?? null
    } catch {
      base = null
    }
    if (!base) return { ok: false, refusal: { reason: 'base_unavailable', status: null, code: null } }
    const compareBase = base
    const read = await attempt(() => projectStore.loadFlowFileDiff(pid, flowId, path, { base: compareBase }))
    if (!read.ok) return read
    if (read.value.baseBranch !== compareBase) return { ok: false, refusal: { reason: 'base_mismatch', status: null, code: null } }
    return { ok: true, value: { base: compareBase, status: read.value.status, old: read.value.old, new: read.value.new } }
  },
  notify: menuToast,
}

const isArrangeCommand = (command: string): command is DesignerArrangeCommand =>
  DESIGNER_ARRANGE_GROUPS.some((group) => (group as readonly string[]).includes(command))
const contextMenu = useDesignerContextMenu({
  center,
  projectId: () => projectId.value,
  canSelectAll: () => isMenuCommandEnabled('edit.select-all', runPhase.value, menuTargets.value),
  selectAll: (flowId) => {
    if (center.state.activeFlowId === flowId) onTopCommand('edit.select-all')
  },
  archive: {
    read: (flowId) => projectStore.readFlowArchive(flowId),
    busy: (flowId) => !!projectStore.archiveBusy[flowId],
    running: archiveRunActiveFor,
    // F150-2: the row's Project, not the active tab's.
    archiveFlow: (pid, flowId) => archiveFlow(flowId, pid),
    restoreFlow: (pid, flowId) => changeArchive(flowId, false, pid),
  },
  projectGitEnabled: (pid) => projectStore.knownGitEnabled?.[pid],
  copyDocumentId: (docId) => { void copyToClipboard(docId) },
  // F150-2: the window opens on the row's Project, whichever tab is active.
  openFlowBaseBranch: (pid, flowId) => {
    flowBaseTarget.value = { projectId: pid, flowId }
  },
  // F150 작업 C: a row's menu opens the dialog on that row's Project.
  openGroupCreate: (pid) => {
    if (isMenuCommandEnabled('group.new', runPhase.value, menuTargets.value)) openFileDialog('group-new', pid)
  },
  openFlowCreate: (pid, groupId) => {
    flowCreateGroup.value = groupId
    openFileDialog('flow-new', pid)
  },
  selectPalette: (definition) => {
    selectedPalette.value = definition
  },
  arrange: {
    groups: DESIGNER_ARRANGE_GROUPS,
    enabled: (command) => isArrangeCommand(command) && isMenuCommandEnabled(command, runPhase.value, menuTargets.value),
    run: (flowId, command) => {
      if (isArrangeCommand(command) && center.state.activeFlowId === flowId) onTopCommand(command)
    },
  },
  server: menuServer,
  layout: () => [layout.leftCollapsed, layout.rightCollapsed, layout.activeLeftMode, layout.activeRightTool],
})
</script>

<style scoped>
/* Fills main.gui-route-content, which is the whole viewport on the Designer route (App.vue
   renders no Topbar / Sidebar there), and never scrolls itself; each area scrolls inside. */
.designer-shell {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
}

/* Mounted and laid out, only not drawn, until the saved Dock sizes are read. */
.designer-shell > .is-awaiting-sizes {
  visibility: hidden;
}

.run-command-recovery {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  padding: 0.4rem 0.75rem;
  font-size: 0.8rem;
  border-bottom: 1px solid var(--fg2-border);
}

/* No ≤1120px rule: App.vue keeps the full-screen Designer route pinned to the viewport at
   every width, so the Shell always has a height and each area scrolls inside. */
</style>
