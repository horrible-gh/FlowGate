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
  <div class="designer-shell" data-test="designer-shell" @keydown.esc="selectedPalette = null">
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
      @close-notifications="notificationsOpen = false"
      :run-phase="runPhase"
      :density="top.density"
      :zoom="zoom"
      :window-state="windowState"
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
      @show-tab="onShowTab"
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
      :left-resizable="!layout.leftCollapsed"
      :right-resizable="!layout.rightCollapsed"
      :fit-keep="fitKeep"
      @resize-left="onResizeLeft"
      @resize-right="onResizeRight"
      @resize-end="saveSizes"
    >
      <template #left>
        <DesignerLeftDock
          :project-id="projectId"
          :active-flow="activeFlowRef"
          :mode="layout.activeLeftMode"
          :collapsed="layout.leftCollapsed"
          :unselected="!hasWorkTarget"
          :explorer-request="explorerRequest"
          :refresh-token="explorerRefreshToken"
          :file-refresh-token="fileRefreshToken"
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
          @show-tool="onShowTab"
        />
      </template>
      <template #right>
        <DesignerRightDock
          :project-id="projectId"
          :active-flow="activeFlowRef"
          :tool="layout.activeRightTool"
          :collapsed="layout.rightCollapsed"
          :unselected="!hasWorkTarget"
          :selected-palette-id="selectedPalette?.itemId ?? null"
          :source-locked="sourceLocked"
          :flow-running="flowRunning"
          @update:tool="layout.activeRightTool = $event"
          @palette-select="selectedPalette = $event"
          @palette-drag-start="selectedPalette = null"
        />
      </template>
    </DesignerBody>
    <DesignerTaskbar :has-flow="hasWorkTarget" @pin="onTaskbarPin" />

    <DesignerOpenDialog
      :open="dialog === 'group-open'"
      kind="group"
      :project-id="projectId"
      @close="dialog = null"
      @open-group="onGroupChosen"
    />
    <DesignerOpenDialog
      :open="dialog === 'flow-open'"
      kind="flow"
      :project-id="projectId"
      @close="dialog = null"
      @open-flow="onFlowChosen"
    />
    <DesignerGroupCreateDialog :open="dialog === 'group-new'" :project-id="projectId" @close="dialog = null" @created="onGroupCreated" />
    <DesignerFlowCreateDialog
      :open="dialog === 'flow-new'"
      :project-id="projectId"
      :group-id="flowCreateGroup ?? flowCreateGroupId"
      @close="dialog = null"
      @created="onFlowCreated"
    />
    <FlowBaseBranchDialog :open="flowBaseTarget !== null" :project-id="projectId"
      :group-id="flowBaseTarget?.flowId ?? null" @close="flowBaseTarget = null" @saved="explorerRefreshToken += 1" />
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
// the File menu. Every item reaches the product function that
// already exists, nothing is a separate behaviour of the menu:
//   · New Project / Project Open… / Recent Project — the Project Dialog and its "열기" (0040): the store
//     opens the Dialog (with the create child for New Project) or opens the recent Project the way
//     "열기" does; the Explorer selects the opened Project through the same explicit-open signal.
//   · Project Close — the store clears the current Project; Explorers and Center follow (0042).
//   · New Group / Group Open… / Recent Group — the Group is selected and opened (its Flow list unfolded)
//     in the Project Explorer; a new Group is created through the store and the tree re-read.
//   · Group Close — the Group chosen in the Explorer is folded and the selection cleared. The
//     Explorer selection is listened to for this alone; it still does not activate anything.
//   · New Flow / Flow Open… / Recent Flow — the same opening as the Explorer's double click (select +
//     open in the Center); a new Flow is created through the store and the tree re-read.
//   · Flow Close — closes the active Flow tab, as the tab's own close does.
//   · Designer 닫기 — this Shell is router-free; it emits `close-designer` and the App Shell
//     moves to the Dashboard.
// Availability follows each command's precondition (designerTop.ts DesignerMenuTargets). Recent
// Project / Group / Flow entries are recorded in the store when a Project is opened and when
// this Shell opens a Group or Flow; the Group / Flow lists show the current Project's entries.
//
// flowgate.v02.0053 T#9 — the run buttons run the Flow on the server. 다음 단계 / 전체 실행 / 중지 go to
// the Center session (center/run/flowRunControl.ts: start or resume, one step, stop); the buttons' state
// (`top.runMode`) and the Toolbar's run dot follow the run the session read back, never the click alone.
// A refused run shows one short toast (its reason in plain words, no code); nothing else is written.
//
// (CH contracts C / D) — alignment / layout acts on the open Flow's cards through the
// Center session: the six alignment / two equal distribution commands arrange its selected cards and auto-layout lays every
// movable card out by the server's auto placement rules, only when that command is chosen. Each is one entry
// of the Flow's undo / redo, as a card drag is.
// direction commands and a notice when candidate validation rejects a layout.
//
// the density (wide / normal / narrow / freeform) is how finely a card drag moves: the
// Toolbar radios and the View menu set the one value (`top.density`, screen state only), and its move step
// (DENSITY_MOVE_STEP) goes to the Canvas, which applies it to the drags that follow — one card or the dragged
// selection alike. Choosing a density moves no card, saves nothing, adds no undo entry, changes no zoom and
// neither starts nor stops auto-layout.
//
// flowgate.v02.0056 F2-1: a refused Canvas [승인] is a toast as well (its code's sentence and the server's message;
// a refused document is named with why and the documents approved before it, and that toast stays until closed);
// a stopped run with cards approved meanwhile shows "멈춤 · 다음 카드 N개 대기" in the band.
//
// the run buttons follow the open Flow's run phase (idle / running / paused / stopping) and
// each sends one command to the Center session — 다음 단계 / 전체 실행 (step / full), 일시정지, 재개, 중지; 재실행 is never
// available. The band shows the run's status, command, idle reason and executions. The 0061 refusals whose wording is
// the server's (graph_run_locked, graph_git_required, …) show the server's message in the same toast. While the Flow's
// run locks it, the Conversation's AI source access mode cannot change (`sourceLocked`, WP answer 2) — its messages
// and read use stay as they are; the Canvas / Inspector lock is the Center session's, a separate rule.
//
// a card's Hold is written through the card settings (features/document) the Center source is
// given (it is read with the Graph); a refused Hold 설정 / 해제 is a toast as well (with the server's message: graph_run_locked,
// graph_hold_done_node, …).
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
// (NR the earlier change, Q #510 E-1) — an F5 brings the working screen back. See
// "F5 restore" below.
import PermissionNote from '@/components/ui/PermissionNote.vue'
import { useCapabilities } from '@shared/permissions/capabilities'
import { denialLines } from '@shared/permissions/denial'
import { createRunFailurePublisher, resolveSessionStorage, runErrorText as requestErrorText } from './runFailureToast'
import { isCompletedNoop, type AckRun } from '../center/run/completedCommandAck'
import { AiRoleSetupModeless } from '@/features/ai'
import { createFirstRunAiSetup } from '@/features/ai'
import { RunResultDetailWindow, RunResultWindow, attachmentPendingLine, createRunResultWatch, runWaitText } from '@/features/ai'
import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import DesignerTaskbar from './DesignerTaskbar.vue'
import type { TaskbarPin } from './taskbarIcons'
import { documentRead, reviewActivityRead, reviewDocumentRead, reviewErrorOf, reviewRunRead, reviewRunStart, settingsNodeHoldWrite } from '@/features/document'
import { useProjectStore, type CreatedGroup, type DesignerSessionSnapshot, type DesignerSessionTab, type GroupTreeNode } from '@/features/project'
import type { FlowArchiveState } from '@/features/project'
import { flowArchiveReason } from '../archive/flowArchiveReason'
import ToastHost, { type ToastHostItem } from '../../../components/ui/ToastHost.vue'
import ConfirmDialog from '../../../components/ui/ConfirmDialog.vue'
import { copyToClipboard } from '@/core/interaction/clipboard'
import { createDesignerCenterSession, type ArrangeKind, type CanvasNodeSpec, type FlowRunFailure } from '../center/designerCenterSession'
import { createServerFlowGraphSource } from '../center/graph/serverFlowGraphSource'
import type { V01RunOutcome } from '../center/run/v01RunControl'
import DesignerFlowCreateDialog, { type DesignerCreatedFlow } from '../fileMenu/DesignerFlowCreateDialog.vue'
import FlowBaseBranchDialog from '../fileMenu/FlowBaseBranchDialog.vue'
import DesignerGroupCreateDialog from '../fileMenu/DesignerGroupCreateDialog.vue'
import DesignerOpenDialog from '../fileMenu/DesignerOpenDialog.vue'
import { paletteNodeSpec, placedPaletteDefinition, readPaletteDragData, PALETTE_DRAG_MIME, type PaletteItemDefinition } from '../palette/paletteCatalog'
import DesignerContextMenu from '../contextMenu/DesignerContextMenu.vue'
import { useDesignerContextMenu, type DesignerMenuServerDeps, type MenuActionResult } from '../contextMenu/attach/designerMenuConnector'
import {
  buildExplorerProject,
  projectNodeId,
  type ExplorerFlow,
  type ExplorerGroup,
  type ExplorerSelection,
  type ExplorerStateRequest,
  type ProjectExplorerFlowEvent,
} from '../projectExplorer/projectExplorerTree'
import {
  DENSITY_MOVE_STEP,
  DESIGNER_ARRANGE_GROUPS,
  arrangeSelectionMinimum,
  autoLayoutDirectionOf,
  createDesignerTopState,
  isMenuCommandEnabled,
  nextRunPhase,
  runBandView,
  runCommandHold,
  runPhaseOf,
  zoomPercent,
  type DesignerArrangeCommand,
  type DesignerDensity,
  type DesignerMenuTargets,
  type DesignerRecentLists,
  type DesignerRecentRequest,
  type DesignerTopCommand,
  type DesignerWindowPanel,
  type DesignerWindowState,
  type DesignerWindowTab,
} from '../top/designerTop'
import DesignerBody from './DesignerBody.vue'
import DesignerCenterColumn from './DesignerCenterColumn.vue'
import DesignerLeftDock from './DesignerLeftDock.vue'
import DesignerRightDock from './DesignerRightDock.vue'
import DesignerTop from './DesignerTop.vue'
import FlowAttachmentHost from '../flowAttachments/FlowAttachmentHost.vue'
import FlowTerminalHost from '../flowTerminal/FlowTerminalHost.vue'
import {
  DESIGNER_LAYOUT_DEFAULTS,
  DESIGNER_LEFT_MODES,
  DESIGNER_RIGHT_TOOLS,
  clampBottomHeight,
  clampLeftWidth,
  clampRightWidth,
  createDesignerLayout,
  dockSizesFromStored,
  dockSizesOf,
  fitBottomHeight,
  fitDockWidths,
  leftColumnWidth,
  rightColumnWidth,
  sameDockSizes,
  type DesignerDockSizes,
  type DesignerFitKeep,
  type DesignerLeftMode,
  type DesignerRightTool,
} from './designerLayout'

const emit = defineEmits<{
  /** File › Designer 닫기: the App Shell leaves the Designer (this Shell owns no router). */
  'close-designer': []
}>()

const projectStore = useProjectStore()
const { t, te } = useI18n()

const layout = reactive(createDesignerLayout())

// --- Dock sizes: saved per person -----------------------------------------------------------------------------------
// `layout.leftWidth / rightWidth / bottomHeight` are the sizes the person chose. They are read from the server when
// the Designer opens, and saved when a resize handle is let go and on Window › Reset window layout. A window too small for them
// only draws them smaller (DesignerBody / DesignerCenterColumn) — nothing here changes, so nothing is saved.
const SIZES_WAIT_MS = 1500
/** False only while the first read is on its way: the Body is kept unseen so the default sizes never flash. */
const sizesReady = ref(false)
/** The Dock dragged last keeps its width when the Body is too narrow for both (the other gives way first). */
const fitKeep = ref<DesignerFitKeep>(null)
/** What the server holds, as far as this screen knows; null = unknown, so the next save is always sent. */
let savedSizes: DesignerDockSizes | null = null
/** A size was changed here since the read started — a late answer must not undo it. */
let sizesTouched = false
let sizesReadSeq = 0
let sizesWaitTimer: ReturnType<typeof setTimeout> | null = null
let sizesSaveChain: Promise<void> = Promise.resolve()
let shellGone = false

function readSizes(): void {
  const seq = ++sizesReadSeq
  sizesTouched = false
  void projectStore.loadDesignerDockSizes().then((stored) => {
    if (shellGone || seq !== sizesReadSeq) return
    if (stored) {
      const sizes = dockSizesFromStored(stored)
      savedSizes = sizes
      if (!sizesTouched) Object.assign(layout, sizes)
    }
    showBody()
  }, showBody)
}

function showBody(): void {
  if (sizesWaitTimer !== null) clearTimeout(sizesWaitTimer)
  sizesWaitTimer = null
  sizesReady.value = true
}

// The saves go one after another, each sending the sizes of its moment; equal to what the server holds = no request.
// A failed save changes nothing on screen and shows nothing: the next let-go sends the sizes again (R §2.2).
function saveSizes(): void {
  sizesSaveChain = sizesSaveChain.then(async () => {
    const sizes = dockSizesOf(layout)
    if (savedSizes && sameDockSizes(savedSizes, sizes)) return
    const saved = await projectStore.saveDesignerDockSizes(sizes).catch(() => false)
    savedSizes = saved ? sizes : null
  })
}

// A drag starts from the size on screen, which a small window may be drawing smaller than the chosen one — the
// bounds are therefore judged against what is drawn, and the dragged size becomes the chosen one.
function shownWidths(bodyWidth: number): { left: number; right: number } {
  return fitDockWidths(leftColumnWidth(layout), rightColumnWidth(layout), !layout.leftCollapsed, !layout.rightCollapsed, bodyWidth, fitKeep.value)
}

function onResizeLeft(width: number, bodyWidth: number): void {
  const shown = shownWidths(bodyWidth)
  sizesTouched = true
  fitKeep.value = 'left'
  layout.leftWidth = clampLeftWidth({ ...layout, leftWidth: shown.left, rightWidth: layout.rightCollapsed ? layout.rightWidth : shown.right }, width, bodyWidth)
}

function onResizeRight(width: number, bodyWidth: number): void {
  const shown = shownWidths(bodyWidth)
  sizesTouched = true
  fitKeep.value = 'right'
  layout.rightWidth = clampRightWidth({ ...layout, rightWidth: shown.right, leftWidth: layout.leftCollapsed ? layout.leftWidth : shown.left }, width, bodyWidth)
}

function onResizeBottom(height: number, columnHeight: number): void {
  sizesTouched = true
  layout.bottomHeight = clampBottomHeight({ ...layout, bottomHeight: fitBottomHeight(layout.bottomHeight, columnHeight) }, height, columnHeight)
}

// Window › Reset window layout: the three sizes, both Docks expanded, the Project / Palette tabs — at once, with no
// confirmation. The default sizes are saved too. Nothing else (Canvas view, Flow tabs, windows) is touched; already
// at the defaults, nothing happens.
function resetWindowLayout(): void {
  sizesTouched = true
  fitKeep.value = null
  Object.assign(layout, DESIGNER_LAYOUT_DEFAULTS)
  saveSizes()
}

readSizes()
sizesWaitTimer = setTimeout(showBody, SIZES_WAIT_MS)
// Another person logging in on this screen (the session owner changes) gets their own sizes.
watch(() => projectStore.designerSessionOwner, (owner, before) => {
  if (owner && before && owner !== before) {
    savedSizes = null
    readSizes()
  }
})
onBeforeUnmount(() => {
  shellGone = true
  if (sizesWaitTimer !== null) clearTimeout(sizesWaitTimer)
  sizesWaitTimer = null
})

const top = reactive(createDesignerTopState())

const projectId = computed<string | null>(() => projectStore.currentProjectId)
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

// S1: real Flow Graphs through the project store's Canvas loaders (the sample
// source stays the session default for tests and previews only).
// flowgate.v02.0045 S3 (D0004 §2.3 "Palette 연결"): a Palette card dropped on the Canvas becomes a
// node of the Flow's Graph draft. The Shell is the only part that knows both: it tells the Center
// session which node a drop means, so the Palette and the Canvas never know each other.
const aiSetup: ReturnType<typeof createFirstRunAiSetup> = createFirstRunAiSetup({
  context: (): string | null => projectStore.designerSessionOwner && projectId.value && center.state.activeFlowId
    ? `${projectStore.designerSessionOwner}\n${projectId.value}\n${center.state.activeFlowId}` : null,
})
const center = createDesignerCenterSession({
  readArchive: (flowId) => projectStore.readFlowArchive(flowId),
  // the first AI setup is applied to the Flow whose command waits for it.
  beforeRunPrepare: (flowId) => aiSetup.request(flowId),
  runSetupCurrent: () => aiSetup.current(),
  // flowgate.v02test.0001 B0001 §2: a v0.1 Flow's 다음 단계 / 전체 실행 are its work documents' existing v0.1 single run.
  v01Run: {
    start: async (flowId, docId, scope) => (await reviewRunStart({ groupId: flowId, docId, scope })).runId,
    // The started run's own final record: /ai-invoke/active drops a run once it ended (no status), so failure is read here.
    readRun: async (runId) => {
      const run = await reviewRunRead(runId)
      return { finished: run.finished, succeeded: run.succeeded }
    },
    readDocument: async (docId) => {
      const read = await reviewDocumentRead(docId)
      return { reviewStatus: read.record.docReviewStatus ?? null, disposed: read.groupDisposed }
    },
    readActivity: async (flowId) => {
      const activity = await reviewActivityRead(flowId)
      return { active: activity.active, status: activity.status }
    },
  },
  // the document read lets auto-layout follow a v0.1 sequence root's supersede chain.
  // the card Hold of the card context menu goes through the card settings.
  source: createServerFlowGraphSource(projectStore, documentRead, { write: settingsNodeHoldWrite }),
  // every placement (click, drag, context menu) passes here, so a default
  // card's label is made in the language of the placing moment, not of the selection.
  readDrop: (transfer) => {
    const definition = readPaletteDragData(transfer)
    return definition ? paletteNodeSpec(placedPaletteDefinition(definition, (key) => t(key))) : null
  },
})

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

const selectedPalette = ref<PaletteItemDefinition | null>(null)

function onCanvasPlace(flowId: string, x: number, y: number) {
  const definition = selectedPalette.value
  if (!definition) return
  const transfer = { getData: (type: string) => type === PALETTE_DRAG_MIME ? JSON.stringify(definition) : '' }
  if (center.dropOnCanvas(flowId, transfer, x, y)) selectedPalette.value = null
}

watch(() => center.state.activeFlowId, () => { selectedPalette.value = null })

// flowgate.v02.0113 T#5 (0030-M §5, 7-1): the run result windows. A 다음 단계 / 전체 실행 command the server took is watched
// each time its Flow's run is idle again; only a completed or failed command opens the 1st window, once (a step boundary,
// a manual write wait or a branch waiting shows on the Canvas only, and a waiting command that may still go on with a
// person's save stays watched until its real end). Another Project or session drops the watches and the windows.
// flowgate.v02.0117 T#4: a command that ended waiting for a person (T#1 TR §5: Human writing·승인 대기, also the manual write
// wait of a role set to 사용하지 않음) is told once per run and reason in the existing toast below (`tellRunWait`).
const runResult = createRunResultWatch({
  load: (runId, commandSeq) => projectStore.loadFlowCommandResult(runId, commandSeq),
  tell: (result) => tellRunWait(result),
})
// every run observation of a watched Flow goes to its watch (running too: the watch keeps the
// latest), and a Flow whose tab closed drops its watch (`forget`).
const isOpenTab = (flowId: string) => center.state.tabs.some((tab) => tab.flowId === flowId)
// the name of the Flow the shown result is of, for the windows' titles. A result is only watched
// while its Flow's tab is open, so the name is taken from that tab when the result shows (seq) and kept: the window
// still names it after the tab is closed. While the tab stays open its current name (a rename) wins; the flow id is
// the last resort.
const runResultFlowSnapshot = ref<{ flowId: string; name: string } | null>(null)
watch(() => runResult.state.seq, () => {
  const flowId = runResult.state.result?.flowId
  const name = flowId ? center.state.tabs.find((tab) => tab.flowId === flowId)?.name : undefined
  runResultFlowSnapshot.value = flowId && name ? { flowId, name } : null
}, { flush: 'sync', immediate: true })
const runResultFlowName = computed(() => {
  const flowId = runResult.state.result?.flowId
  if (!flowId) return null
  const live = center.state.tabs.find((tab) => tab.flowId === flowId)?.name
  const kept = runResultFlowSnapshot.value?.flowId === flowId ? runResultFlowSnapshot.value.name : null
  return live || kept || flowId
})
// The recovery signal has a server-provided sequence; observations never create it.
watch(() => center.state.tabs.map(tab => [tab.flowId, center.state.runs[tab.flowId]?.confirmedCommand] as const), (entries, previous) => {
  for (const [flowId, command] of entries) {
    if (command && previous?.find(([id]) => id === flowId)?.[1] !== command) {
      runResult.armCommand(flowId, command)
      toasts.value = toasts.value.filter(item => item.commandRequestId !== command.commandRequestId)
    }
  }
}, { flush: 'sync' })
function discardCorruptRunCommand() {
  const recovery = center.activeRun.value?.commandRecovery
  if (recovery?.discardCorrupt && window.confirm(t('gui.designer.top.run_command_recovery.discard_warning'))) void recovery.discardCorrupt()
}
watch(
  () => Object.keys(runResult.pending).map((flowId) => {
    const run = center.runStatus(flowId).run
    return [flowId, isOpenTab(flowId), run?.runId ?? '', run?.status ?? '', run?.lastEventSeq ?? ''].join('|')
  }).join('\n'),
  () => {
    for (const flowId of Object.keys(runResult.pending)) {
      if (isOpenTab(flowId)) runResult.observe(flowId, center.runStatus(flowId).run)
      else runResult.forget(flowId)
    }
  },
)
// a watch whose reads ran out of retries (`stalled`) reads again when its run is read again — a
// reconnect's resync reads every open Canvas and run (projectEvents → flowCanvasEvents), even when nothing changed — and
// when this browser tab is shown again.
function recheckRunResults() {
  for (const flowId of Object.keys(runResult.pending)) {
    if (runResult.pending[flowId]?.stalled) runResult.recheck(flowId, center.runStatus(flowId).run)
  }
}
watch(() => Object.keys(runResult.pending).map((flowId) => center.runStatus(flowId).run), recheckRunResults)
function onVisibilityRecheck() {
  if (document.visibilityState === 'visible') recheckRunResults()
}
document.addEventListener('visibilitychange', onVisibilityRecheck)
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityRecheck)
  runResult.dispose()
})
watch([projectId, () => projectStore.designerSessionOwner], () => runResult.clear())
watch([() => center.state.activeFlowId, projectId, () => projectStore.designerSessionOwner], () => aiSetup.cancel(), { flush: 'sync' })
onBeforeUnmount(() => aiSetup.cancel())

// the run buttons follow the server run of the open Flow (the Center
// session's): its phase decides which two show; while a command is answered every run button waits (`runBusy`).
// the phase and the band follow the session's confirmed run status (the run read, else the Canvas read's);
// until it is confirmed no run command is available (`runUnknown`).
const runPhase = computed(() => {
  if (!center.canRun) return top.runPhase
  // Show the pending Stop immediately; the existing action guard prevents duplicate requests.
  if (center.activeRun.value?.action === 'stop') return 'stopping'
  return runPhaseOf(center.activeRunStatus.value.run?.status)
})
// The band: status, command, idle reason, executions and the cards waiting for the next command (O1 §4-2's place).
const runBand = computed(() => (hasWorkTarget.value ? runBandView(center.activeRunStatus.value.run) : null))
// WP answer 2: the Conversation's source access mode waits while the open Flow's run is locked — the earlier implementation: and while
// its run status is not confirmed (the session's `unknown` lock). Messages, viewing, panning and zooming go on.
const sourceLocked = computed(() => hasWorkTarget.value && center.activeRunMarks.value.lock !== null)
// Archive and unknown locks restrict editing but do not indicate an active Flow run.
const flowRunning = computed(() => hasWorkTarget.value && center.activeRunMarks.value.lock === 'run')

// a toast keeps what it says as meaning — the refusal, the notice, the menu's own words —
// and its sentence is built in the current language each time it renders, so a toast still on screen (a refused
// document's stays until it is closed) follows a language switch. The server's message and the document ids it
// names stay as they were sent.
interface ShellToast {
  readonly commandRequestId?: string | null
  readonly id: string
  readonly tone: NonNullable<ToastHostItem['tone']>
  readonly duration: number | null
  readonly text: () => string
}
const toasts = ref<ShellToast[]>([])
const shownToasts = computed<ToastHostItem[]>(() =>
  toasts.value.map((item) => ({ id: item.id, tone: item.tone, duration: item.duration, message: item.text() })),
)
let toastSeq = 0

function dismissToast(id: string | number) {
  toasts.value = toasts.value.filter((item) => item.id !== id)
}

/** the one short sentence of a v0.1 command that did not go (null: nothing to tell). */
function v01RunErrorKey(outcome: V01RunOutcome): string | null {
  if (outcome.kind === 'busy') return 'gui.designer.top.run_errors.run_already_active'
  if (outcome.kind !== 'failed') return null
  const kind = reviewErrorOf(outcome.error).kind
  if (kind === 'running') return 'gui.designer.top.run_errors.run_already_active'
  if (kind === 'disposed') return 'gui.designer.top.run_errors.flow_disposed'
  if (kind === 'forbidden') return 'gui.designer.top.run_errors.flow_access_denied'
  return 'gui.designer.top.run_errors.other'
}

function runErrorText(error: FlowRunFailure): string {
  return requestErrorText(error, (key, values) => values ? t(key, values) : t(key), te, (key) => {
    const load = error.flowId ? center.state.graphs[error.flowId] : null
    return load?.status === 'ready' ? load.graph.nodes.find((node) => node.id === key)?.title ?? null : null
  })
}

/**
 * flowgate.v02.0056 F2-1: a refused Canvas [승인] — the code's sentence (cardStateView grouping), then the
 * server's own message as it sent it (x-locale) when it says more, then what the refusal names: the refused
 * document, why, and the documents approved before it (document_approval_refused, O1 4-1).
 */
function approvalErrorText(error: FlowRunFailure): string {
  const head = t(error.approval?.labelKey ?? 'gui.designer.center.approval.failure.other')
  const message = error.message.trim()
  const parts = [message && message !== error.code && message !== head ? `${head} — ${message}` : head]
  const refusal = error.refusal
  if (refusal?.docId) parts.push(t('gui.designer.center.approval.refused_document', { doc: refusal.docId }))
  if (refusal?.reason) parts.push(t('gui.designer.center.approval.refused_reason', { reason: refusal.reason }))
  if (refusal?.approvedDocIds.length) parts.push(t('gui.designer.center.approval.approved_documents_named', { docs: refusal.approvedDocIds.join(', ') }))
  return parts.join(' · ')
}

/** flowgate.v02.0061 T#15: a refused Hold 설정 / 해제 — the common sentence and the server's own message when it says more. */
function holdErrorText(error: FlowRunFailure): string {
  const head = t('gui.designer.center.card_menu.hold_failed')
  const message = error.message.trim()
  if (message && message !== error.code) return `${head} — ${message}`
  const key = error.code ? `gui.designer.top.run_errors.${error.code}` : ''
  return key && te(key) ? `${head} — ${t(key)}` : head
}

// 0156 T5 (E1): clear() resets only the observation dedupe on target/session change; the consumed record (a failure
// already shown, closed or not) survives it, so a Flow round trip never brings the same toast back. A new failure has
// a new publicationId and is shown. Reloads are covered by the owner-scoped sessionStorage record for recovered commands.
const runFailurePublisher = createRunFailurePublisher({
  storage: resolveSessionStorage(),
  owner: () => projectStore.designerSessionOwner,
})
watch([projectId, () => center.state.activeFlowId, () => projectStore.designerSessionOwner], () => runFailurePublisher.clear(), { flush: 'sync' })
watch(
  () => center.activeRun.value?.error,
  () => {
    const error = center.activeRun.value?.error
    if (!error || !runFailurePublisher.accept(error)) return
    toastSeq += 1
    const text = () => (error.kind === 'approval' ? approvalErrorText(error) : error.kind === 'hold' ? holdErrorText(error) : runErrorText(error))
    const tone = error.kind === 'approval' && error.approval?.keepButton ? 'warning' : 'danger'
    // A refused document is read, not glanced at: that toast stays until it is closed.
    const duration = error.kind === 'approval' && error.approval?.kind === 'refused' ? null : 4000
    toasts.value = [...toasts.value.slice(-2), { id: `run-${toastSeq}`, text, tone, duration, commandRequestId: error.outcome === 'unconfirmed' ? error.commandRequestId : null }]
  },
)

/**
 * (the discussion ): a run left waiting for a person says why once, in the same toasts — the
 * run's idle reason and the waiting card's state in their existing words (runWaitText). No band, panel or new display.
 */
function tellRunWait(result: Parameters<typeof runWaitText>[0]) {
  toastSeq += 1
  toasts.value = [
    ...toasts.value.slice(-2),
    {
      id: `wait-${toastSeq}`,
      // a command that ended waiting for a person opens no result window, so the toast also
      // tells the AI attachment requests still waiting for a decision.
      text: () => {
        const translate = (key: string, values?: Record<string, unknown>) => (values ? t(key, values) : t(key))
        const pending = attachmentPendingLine(translate, result)
        const wait = runWaitText(result, translate, (key) => te(key))
        return pending ? `${wait} ${pending}` : wait
      },
      tone: 'info',
      duration: 6000,
    },
  ]
}

// A rejected candidate does not move cards; show its reason once.
watch(
  () => center.layoutNotice.value?.seq ?? 0,
  (seq) => {
    const notice = center.layoutNotice.value
    if (!seq || !notice) return
    const base = 'gui.designer.top.layout_notices'
    const reason = notice.reason
    toastSeq += 1
    toasts.value = [
      ...toasts.value.slice(-2),
      {
        id: `layout-${toastSeq}`,
        text: () => `${t(`${base}.invalid`)} ${t(`${base}.invalid_reasons.${reason}`)}`,
        tone: 'warning',
        duration: 6000,
      },
    ]
  },
)

// The run buttons' UI state belongs to a target; it does not outlive it.
watch(hasWorkTarget, (has) => {
  if (!has) {
    top.runPhase = 'idle'
    selectedPalette.value = null
  }
})

// A Flow of the previous Project is never carried over: a new Project clears the Center.
watch(
  projectId,
  (id) => {
    center.setProject(id)
  },
  { immediate: true },
)

onMounted(() => {
  projectStore.takeExplicitOpen()
  // the F5 restore, else the screen is saved from here on.
  startRestore()
  if (!restoring) {
    saving = true
    save()
  }
})

// send pending Canvas saves and close the Canvas change stream with the Shell.
// a waiting restore ends with the Shell; the snapshot stays for the next entry.
onBeforeUnmount(() => {
  endRestore()
  center.dispose()
})

// The Toolbar shows the zoom the active Canvas last reported (100% before it reports one).
const zoom = computed(() => zoomPercent(center.activeView.value?.viewport?.zoom))

// Inspector and Minimap have no hide state yet, so the Window menu shows them as displayed.
const windowState = computed<DesignerWindowState>(() => ({
  panels: { left: !layout.leftCollapsed, right: !layout.rightCollapsed, inspector: true, minimap: true },
  activeTabs: [layout.activeLeftMode, layout.activeRightTool],
}))

function onTogglePanel(panel: DesignerWindowPanel) {
  if (panel === 'left') layout.leftCollapsed = !layout.leftCollapsed
  else if (panel === 'right') layout.rightCollapsed = !layout.rightCollapsed
}

// A tab move opens its panel when hidden, then switches to that tab (0001-R §3.5).
function onShowTab(tab: DesignerWindowTab) {
  if (tab === 'project' || tab === 'file') {
    layout.leftCollapsed = false
    layout.activeLeftMode = tab
  } else {
    layout.rightCollapsed = false
    layout.activeRightTool = tab
  }
}

// --- File menu ---------------------------------------------------------------

type FileMenuDialog = 'group-open' | 'flow-open' | 'group-new' | 'flow-new' | null

const dialog = ref<FileMenuDialog>(null)
const flowBaseTarget = ref<{ projectId: string; flowId: string } | null>(null)
watch(projectId, () => { flowBaseTarget.value = null }, { flush: 'sync' })

// The Project Explorer's current selection, kept for Group Close (which Group to fold) and for the
// default Group of New Flow. It is not a work target (0042): nothing here activates on it.
const explorerSelection = ref<ExplorerSelection>(null)

const menuTargets = computed<DesignerMenuTargets>(() => ({
  project: projectId.value !== null,
  group: explorerSelection.value?.kind === 'group',
  flow: hasWorkTarget.value,
  readOnly: !!center.state.activeFlowId && center.isFlowReadOnly(center.state.activeFlowId),
  // the open Flow's structure edit history (Toolbar buttons and Edit menu); the earlier change
  // it waits while the Flow's run locks the structure.
  canUndo: center.activeEdit.value?.canUndo === true && center.activeRunMarks.value.lock === null,
  canRedo: center.activeEdit.value?.canRedo === true && center.activeRunMarks.value.lock === null,
  // a run command of the open Flow is being answered.
  runBusy: !!center.activeRun.value?.action,
  runStopping: center.activeRun.value?.action === 'stop',
  runStopRetry: center.activeRun.value?.error?.action === 'stop'
    && center.activeRun.value.error.targetRunId === center.activeRun.value.run?.runId
    && (center.activeRun.value.error.status === null || center.activeRun.value.error.status >= 500),
  // the open Flow's run status is not confirmed yet (being read, or the read failed).
  runUnknown: center.canRun && !center.activeRunStatus.value.known,
  // 0090: the server refused this person `project.run` in this project (Run menu and Toolbar buttons off, Stop stays).
  runRefused: runRefusal.value !== null,
  // flowgate.v02.0143 T#1: an automatic Q&A responder answers the open Flow's idle run — 다음 단계 / 전체 실행 wait.
  runHold: center.canRun && runCommandHold(center.activeRunStatus.value.run),
  // alignment (2+) / equal distribution (3+) need that many selected cards.
  selectedCount: center.activeView.value?.selectedNodeIds.length ?? 0,
}))

// The recent lists the Menu Bar shows: every opened Project; the Groups / Flows of the current
// Project only (a Flow of another Project could not be opened in this Center anyway).
const recent = computed<DesignerRecentLists>(() => {
  const pid = projectId.value
  return {
    project: projectStore.recentProjects.map(({ id, name }) => ({ id, name })),
    group: pid ? projectStore.recentGroups.filter((g) => g.projectId === pid).map(({ id, name }) => ({ id, name })) : [],
    flow: pid ? projectStore.recentFlows.filter((f) => f.projectId === pid).map(({ id, name }) => ({ id, name })) : [],
  }
})

// What the Shell asks the Project Explorer to show; each request is applied once (seq).
const explorerRequest = ref<ExplorerStateRequest | null>(null)
let explorerRequestSeq = 0

function requestExplorer(request: Omit<ExplorerStateRequest, 'seq'>) {
  explorerRequest.value = { ...request, seq: ++explorerRequestSeq }
  // The result is in the Project Explorer: bring that Explorer to the front of the left Dock.
  layout.activeLeftMode = 'project'
}

// Bumped after a Group / Flow was created so the Explorer re-reads the tree it shows.
const explorerRefreshToken = ref(0)
// bumped after a context menu command changed the open Flow's worktree (the File Explorer re-reads).
const fileRefreshToken = ref(0)

// The display tree of the current Project as the Explorer derives it, from the store's cache
// (the Explorer has read it by the time a Group / Flow can be opened). Null before that.
function explorerProject(pid: string) {
  const nodes = projectStore.getCachedGroupTree(pid)
  return nodes ? buildExplorerProject(nodes, projectNodeId(pid)) : null
}

// The Group's display name for the recent list. `known` is the name the caller already holds
// (the create dialog's Group select); otherwise the cached tree, and when that cache is empty
// (a create has just invalidated it, or the tree is not read yet) the name recorded before,
// so a recent entry is never overwritten with the raw `module:<project>:<key>` id.
function groupNameOf(pid: string, groupId: string, known?: string): string {
  if (known) return known
  return (
    explorerProject(pid)?.groups.find((group) => group.id === groupId)?.name ??
    projectStore.recentGroups.find((group) => group.id === groupId && group.projectId === pid)?.name ??
    groupId
  )
}

// Default Group for New Flow: the Group chosen in the Explorer, else the active Flow's Group.
const flowCreateGroupId = computed<string | null>(() => {
  const pid = projectId.value
  if (!pid) return null
  const selected = explorerSelection.value
  if (selected?.kind === 'group') return selected.id
  const flowId = activeFlowRef.value?.groupId ?? null
  if (flowId === null) return null
  return explorerProject(pid)?.groups.find((group) => group.flows.some((flow) => flow.id === flowId))?.id ?? null
})

// Every way of opening a Flow ends here — the Explorer's double click / Enter (`reveal` false:
// the Explorer already shows that selection), Flow Open…, Recent Flow and a new Flow (`groupName`:
// the name the create dialog showed, since the tree cache is being re-read at that moment). The
// Center session ignores an activation for another Project.
function openFlow(payload: ProjectExplorerFlowEvent, reveal: boolean, groupName?: string, seedNode?: CanvasNodeSpec) {
  center.openFlow(payload, seedNode ? { seedNode } : undefined)
  projectStore.recordRecentFlow({ id: payload.flowId, name: payload.flowName, projectId: payload.projectId, groupId: payload.groupId })
  projectStore.recordRecentGroup({ id: payload.groupId, name: groupNameOf(payload.projectId, payload.groupId, groupName), projectId: payload.projectId })
  if (reveal) requestExplorer({ select: { kind: 'flow', id: payload.flowId }, expand: [payload.groupId] })
}

function onActivateFlow(payload: ProjectExplorerFlowEvent) {
  openFlow(payload, false)
}

// Opening a Group: it is selected in the Project Explorer and its Flow list unfolded.
function openGroup(group: { id: string; name: string }, pid: string) {
  projectStore.recordRecentGroup({ id: group.id, name: group.name, projectId: pid })
  requestExplorer({ select: { kind: 'group', id: group.id }, expand: [group.id] })
}

function onGroupChosen(group: ExplorerGroup) {
  dialog.value = null
  const pid = projectId.value
  if (pid) openGroup(group, pid)
}

function onFlowChosen(flow: ExplorerFlow) {
  dialog.value = null
  const pid = projectId.value
  if (pid) openFlow({ projectId: pid, groupId: flow.groupId, flowId: flow.id, flowName: flow.name }, true)
}

function onGroupCreated(created: CreatedGroup) {
  dialog.value = null
  const pid = projectId.value
  if (!pid) return
  explorerRefreshToken.value += 1
  openGroup({ id: created.id, name: created.title }, pid)
}

function onFlowCreated(created: DesignerCreatedFlow) {
  dialog.value = null
  const pid = projectId.value
  if (!pid) return
  explorerRefreshToken.value += 1
  openFlow(
    { projectId: pid, groupId: created.groupId, flowId: created.id, flowName: created.title },
    true,
    created.groupName,
    defaultFlowNode(),
  )
}

// flowgate.v02.0045 T0019: a new Flow starts with one 요구사항 node on its Canvas (a document node of
// the root type R, L0009 §2.5.1), added to its Graph draft by the Center session.
function defaultFlowNode(): CanvasNodeSpec {
  return {
    nodeType: 'document',
    docType: 'R',
    paletteItemId: null,
    label: t('gui.designer.center.node_kinds.requirement'),
    kind: 'requirement',
  }
}

// flowgate.v02.0060 T#2: the Group a context menu's 새 플로우 named, for that dialog only (null = the default above).
const flowCreateGroup = ref<string | null>(null)
watch(dialog, (next) => {
  if (next !== 'flow-new') flowCreateGroup.value = null
})

function onOpenRecent(request: DesignerRecentRequest) {
  if (request.kind === 'project') {
    const entry = projectStore.recentProjects.find((p) => p.id === request.id)
    if (entry) projectStore.openRecentProject(entry)
    return
  }
  const pid = projectId.value
  if (!pid) return
  if (request.kind === 'group') {
    const entry = projectStore.recentGroups.find((g) => g.id === request.id && g.projectId === pid)
    if (entry) openGroup(entry, pid)
    return
  }
  const entry = projectStore.recentFlows.find((f) => f.id === request.id && f.projectId === pid)
  if (entry) openFlow({ projectId: pid, groupId: entry.groupId, flowId: entry.id, flowName: entry.name }, true)
}

/** Toolbar zoom preset (percent) for the open Flow's Canvas. */
function onZoomSelect(percent: number) {
  const flowId = center.state.activeFlowId
  if (flowId === null || !isMenuCommandEnabled('view.zoom-reset', runPhase.value, menuTargets.value)) return
  center.requestView(flowId, { kind: 'zoom-to', zoom: percent / 100 })
}

// the Toolbar radios and the View menu choose the one density. It only sets the step
// later card drags move in; nothing on the Canvas changes when it is chosen.
function onDensity(level: DesignerDensity) {
  top.density = level
}

/** the step a card drag moves in at the chosen density (null = freeform, none). */
const moveStep = computed(() => DENSITY_MOVE_STEP[top.density])

// The taskbar's pinned buttons run the same paths as the toolbar; [Open project] opens the project list as a floating
// window (File › Open project keeps the modal dialog).
function onTaskbarPin(pin: TaskbarPin) {
  if (pin === 'project') projectStore.openDialog({ window: true })
  else if (pin === 'attachments') onTopCommand('view.attachments')
  else if (pin === 'terminal') onTopCommand('view.terminal')
}

function onTopCommand(command: DesignerTopCommand) {
  if (command === 'view.attachments') { void attachmentHost.value?.open(); return }
  if (command === 'view.terminal') { void terminalHost.value?.open(); return }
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
    case 'project.close':
      projectStore.closeCurrentProject()
      projectStore.clearDesignerSession()
      return
    case 'group.new':
      dialog.value = 'group-new'
      return
    case 'group.open':
      dialog.value = 'group-open'
      return
    case 'group.close': {
      const selected = explorerSelection.value
      if (selected?.kind === 'group') requestExplorer({ select: null, collapse: [selected.id] })
      return
    }
    case 'flow.new':
      dialog.value = 'flow-new'
      return
    case 'flow.open':
      dialog.value = 'flow-open'
      return
    case 'flow.close': {
      const flowId = center.state.activeFlowId
      if (flowId !== null) center.closeFlow(flowId)
      return
    }
    case 'window.reset-layout':
      resetWindowLayout()
      return
    case 'designer.close':
      // an explicit close is not an F5 — the snapshot goes, and neither a waiting restore nor
      // a later change of this Shell writes it again.
      endRestore()
      closing = true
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
            toastSeq += 1
            toasts.value = [...toasts.value.slice(-2), { id: `done-ack-${toastSeq}`, text: () => t('gui.designer.top.run_completed_ack'), tone: 'info', duration: 6000 }]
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

// --- F5 restore (NR the earlier change) -------------------------------------------
// The working screen of this browser tab — the Project, its Explorer Group context (the selected row and the open
// Groups), the Flow tabs in order, the active Flow and the left / right panel tabs — is the store's Designer snapshot.
// The next entry of this tab (an F5, or the Dashboard and back) brings it back while no other Project is current.
// The selected card, Inspector, run state and drafts are not part of it; a Canvas Viewport comes back from the
// server already.
//   · The restore reads the Project's complete tree (final-approved / discarded Groups included) before it opens
//     anything; a Flow or Group not in it (deleted, or another Project's) is left out. A tree read refused with
//     403 / 404 drops the snapshot and leaves the Designer without the Project it set; a passing failure (network,
//     5xx) keeps the Project and the snapshot as they are and is shown over the Explorer's tree with its retry; the
//     restore reads again once the Explorer has read the tree again (that retry, or its refresh).
//   · Flows open as the Explorer's activation opens them, without a default node or a recent entry. A restored tab
//     whose Graph read is refused with 403 / 404 closes (and so leaves the snapshot); a passing failure stays as an
//     error tab with its retry. The saved selection is set without unfolding its Group: the open Groups are as saved.
//   · Every step after an await checks that the restore is still the current one (`restoreSeq`, its Project, its
//     user): Project Close, Designer 닫기, another Project, a logout and leaving the Designer end it, so a late answer
//     neither changes the screen nor writes or drops a snapshot.
//   · What the user changed while it waited stays, even when changed back: an item the user touched (the tabs, the
//     active Flow, the Explorer selection / open Groups, a panel tab) is the user's until the restore ends, a Flow the
//     user closed is not opened again, and restored tabs go after the tabs the user opened.
//   · Saving starts when the restore ends, or at the user's first change while it waits; the saved items it has not
//     confirmed and the user has not changed are kept as `pending`, so the entry state never replaces them.

// The open Groups the Project Explorer reports (update:expanded), next to its selection above.
const explorerExpanded = ref<readonly string[]>([])

/** The restorable items of the screen, each as one comparable value. */
interface ScreenItems {
  readonly tabs: string
  readonly active: string | null
  readonly selection: string
  readonly expanded: string
  readonly left: DesignerLeftMode
  readonly right: DesignerRightTool
}

type ScreenItem = keyof ScreenItems

function screenItems(): ScreenItems {
  return {
    tabs: center.state.tabs.map((tab) => tab.flowId).join('\n'),
    active: center.state.activeFlowId,
    selection: JSON.stringify(explorerSelection.value),
    expanded: [...explorerExpanded.value].sort().join('\n'),
    left: layout.activeLeftMode,
    right: layout.activeRightTool,
  }
}

/** What a snapshot asks to bring back: its fields, with what an earlier restore had not confirmed taken over. */
interface RestoreTarget {
  readonly tabs: DesignerSessionTab[]
  readonly activeFlowId: string | null
  readonly selection: DesignerSessionSnapshot['explorer']['selection']
  readonly expandedGroupIds: string[]
  readonly leftMode: string
  readonly rightTool: string
  /** the run result watches and the results shown, armed again for the Flows it restores. */
  readonly runWatches: NonNullable<DesignerSessionSnapshot['runWatches']>
  readonly runSeen: NonNullable<DesignerSessionSnapshot['runSeen']>
}

function restoreTarget(saved: DesignerSessionSnapshot): RestoreTarget {
  const pending = saved.pending
  return {
    tabs: uniqueTabs([...saved.tabs, ...(pending?.tabs ?? [])]),
    activeFlowId: pending?.activeFlowId !== undefined ? pending.activeFlowId : saved.activeFlowId,
    selection: pending?.explorer.selection ?? saved.explorer.selection,
    expandedGroupIds: [...new Set([...saved.explorer.expandedGroupIds, ...(pending?.explorer.expandedGroupIds ?? [])])],
    leftMode: pending?.leftMode ?? saved.leftMode,
    rightTool: pending?.rightTool ?? saved.rightTool,
    runWatches: saved.runWatches ?? [],
    runSeen: saved.runSeen ?? [],
  }
}

interface RestoreRun {
  readonly seq: number
  readonly pid: string
  readonly owner: string | null
  readonly target: RestoreTarget
  /** True when the restore made the Project current (a refused tree takes it back). */
  readonly setProject: boolean
  /** The screen as last seen while the restore runs (the restore itself changes nothing before it ends). */
  seen: ScreenItems
  /** The items the user changed since the restore began — the user's even when changed back. */
  readonly touched: Set<ScreenItem>
  /** The Flows the user closed meanwhile (and did not open again): neither restored nor kept as pending. */
  readonly closed: Set<string>
  phase: 'reading' | 'pending'
  /** The Explorer's tree when the read failed; a newer one is the retry. */
  failedTree?: readonly GroupTreeNode[]
}

let restoreSeq = 0
let restoring: RestoreRun | null = null
let saving = false
let closing = false

// The failed tree read of a waiting restore ('' = no server message), shown by the Project Explorer with its retry.
const restoreError = ref<string | null>(null)

function endRestore() {
  restoreSeq += 1
  restoring = null
  restoreError.value = null
}

function restoreAlive(run: RestoreRun): boolean {
  return (
    !closing &&
    run === restoring &&
    run.seq === restoreSeq &&
    run.pid === projectStore.currentProjectId &&
    run.owner === projectStore.designerSessionOwner
  )
}

const tabIdsOf = (items: ScreenItems) => (items.tabs ? items.tabs.split('\n') : [])

// Every change seen while a restore runs is the user's, and stays the user's per item until the restore ends.
function noteUserChanges(run: RestoreRun) {
  const now = screenItems()
  for (const item of Object.keys(now) as ScreenItem[]) if (now[item] !== run.seen[item]) run.touched.add(item)
  const open = tabIdsOf(now)
  for (const flowId of tabIdsOf(run.seen)) if (!open.includes(flowId)) run.closed.add(flowId)
  for (const flowId of open) run.closed.delete(flowId)
  run.seen = now
}

function startRestore() {
  const saved = projectStore.readDesignerSession()
  const current = projectStore.currentProjectId
  if (!saved || (current !== null && current !== saved.projectId)) return
  if (current === null) projectStore.restoreCurrentProject(saved.projectId)
  // Directly, before the Project watch would: its setProject would clear tabs this restore has opened by then.
  center.setProject(saved.projectId)
  restoring = {
    seq: ++restoreSeq,
    pid: saved.projectId,
    owner: projectStore.designerSessionOwner,
    target: restoreTarget(saved),
    setProject: current === null,
    seen: screenItems(),
    touched: new Set(),
    closed: new Set(),
    phase: 'reading',
  }
  void readRestoreTree(restoring)
}

async function readRestoreTree(run: RestoreRun) {
  run.phase = 'reading'
  restoreError.value = null
  let nodes: GroupTreeNode[]
  try {
    nodes = await projectStore.fetchGroupTree(run.pid, { includeTerminal: true, includeArchived: true, force: true })
  } catch (error) {
    if (!restoreAlive(run)) return
    const { status } = projectStore.readFailureOf(error)
    if (status === 403 || status === 404) refuseRestore(run)
    else {
      run.phase = 'pending'
      run.failedTree = projectStore.getCachedGroupTree(run.pid)
      restoreError.value = error instanceof Error ? error.message.trim() : ''
    }
    return
  }
  // The Explorer takes the new Project (which clears its Group context) before that context is asked for.
  await nextTick()
  if (restoreAlive(run)) applyRestore(run, nodes)
}

// The Project itself is refused: its snapshot goes, and the Project this restore set with it.
function refuseRestore(run: RestoreRun) {
  endRestore()
  saving = true
  projectStore.clearDesignerSession()
  if (!run.setProject) return
  projectStore.closeCurrentProject()
  menuToast(() => t('gui.designer.project_explorer.load_failed'), 'warning')
}

// A passing failure: the Explorer's next successful tree read (its retry / refresh) is the restore's retry.
watch(
  () => projectStore.getCachedGroupTree(restoring?.pid ?? ''),
  (tree) => {
    const run = restoring
    if (run && run.phase === 'pending' && tree && tree !== run.failedTree && restoreAlive(run)) void readRestoreTree(run)
  },
)

function uniqueTabs(tabs: readonly DesignerSessionTab[]): DesignerSessionTab[] {
  const seen = new Set<string>()
  return tabs.filter((tab) => !seen.has(tab.flowId) && !!seen.add(tab.flowId))
}

function sameSelection(a: ExplorerSelection, b: ExplorerSelection): boolean {
  return a === b || (!!a && !!b && a.kind === b.kind && a.id === b.id)
}

function applyRestore(run: RestoreRun, nodes: GroupTreeNode[]) {
  noteUserChanges(run)
  const { target, touched, closed, pid } = run
  // Ended first, so nothing the restore changes below is taken for the user's.
  endRestore()
  const groups = buildExplorerProject(nodes, projectNodeId(pid))?.groups ?? []
  const flows = new Map(groups.flatMap((group) => group.flows.map((flow) => [flow.id, flow] as const)))
  const groupIds = new Set(groups.map((group) => group.id))
  const userActive = center.state.activeFlowId
  const userLeft = layout.activeLeftMode

  // Flow tabs in their saved order, after the ones the user opened meanwhile; a Flow the user closed stays closed.
  const tabs = target.tabs.filter((tab) => flows.has(tab.flowId) && !closed.has(tab.flowId))
  for (const tab of tabs) {
    if (center.state.tabs.some((open) => open.flowId === tab.flowId)) continue
    center.openFlow({ projectId: pid, flowId: tab.flowId, flowName: flows.get(tab.flowId)!.name })
    graphChecks.value = [...graphChecks.value, { flowId: tab.flowId, pid }]
  }
  const userTabs = touched.has('tabs') || touched.has('active')
  const savedActive = tabs.some((tab) => tab.flowId === target.activeFlowId) ? target.activeFlowId : (center.state.tabs[0]?.flowId ?? null)
  const active = userTabs && userActive !== null ? userActive : savedActive
  if (active !== null) center.activateFlow(active)

  // The Group context, through the request the File menu uses (openGroup would record a recent Group). The selection
  // and the open Groups are each as saved, so a Group folded over its selected Flow stays folded.
  const selected = target.selection
  const inTree =
    selected === null
      ? false
      : selected.kind === 'project'
        ? selected.id === projectNodeId(pid)
        : selected.kind === 'group'
          ? groupIds.has(selected.id)
          : flows.has(selected.id)
  const select = touched.has('selection') ? explorerSelection.value : inTree ? selected : null
  const expand = touched.has('expanded') ? [] : target.expandedGroupIds.filter((id) => groupIds.has(id))
  if (expand.length > 0 || !sameSelection(select, explorerSelection.value)) requestExplorer({ select, expand, reveal: false })

  // The panel tabs after that request, which brings the Project Explorer to the front.
  const savedLeft = DESIGNER_LEFT_MODES.find((mode) => mode === target.leftMode)
  const savedRight = DESIGNER_RIGHT_TOOLS.find((tool) => tool === target.rightTool)
  layout.activeLeftMode = touched.has('left') ? userLeft : (savedLeft ?? userLeft)
  if (!touched.has('right') && savedRight) layout.activeRightTool = savedRight

  // the run result watches of the Flows restored here (the same Project's tree only; a Flow whose
  // Graph read is refused closes, and its watch goes with the tab) — a result shown before the F5 is not shown again.
  const restored = new Set(tabs.map((tab) => tab.flowId))
  runResult.restore(target.runWatches.filter((entry) => restored.has(entry.flowId)),
    target.runSeen.filter((entry) => restored.has(entry.flowId)))

  saving = true
  save()
}

// Restored tabs whose first Graph read has not answered yet. A refused one (403 / 404: no access any more, or removed
// after the tree read) closes; a passing failure stays with its retry. Only for the Project it was opened in.
const graphChecks = ref<{ flowId: string; pid: string }[]>([])

watch(
  () => graphChecks.value.map(({ flowId }) => center.state.graphs[flowId]?.status ?? null),
  () => {
    const waiting: { flowId: string; pid: string }[] = []
    for (const check of graphChecks.value) {
      const load = center.state.graphs[check.flowId]
      if (!load || center.state.projectId !== check.pid) continue
      if (load.status === 'loading') waiting.push(check)
      else if (load.status === 'error' && (load.httpStatus === 403 || load.httpStatus === 404)) center.closeFlow(check.flowId)
    }
    if (waiting.length !== graphChecks.value.length) graphChecks.value = waiting
  },
)

// Another Project, or none (Project Close): a waiting restore ends there, and what is shown from then on is saved.
watch(projectId, (id) => {
  graphChecks.value = graphChecks.value.filter((check) => check.pid === id)
  if (!restoring || restoring.pid === id) return
  endRestore()
  saving = true
  save()
})

// A logout (or another user) ends a waiting restore; nothing is kept while nobody is signed in.
watch(
  () => projectStore.designerSessionOwner,
  () => {
    if (restoring) endRestore()
  },
)

/** The Group of each Flow, from the trees of the Project read so far. */
function flowGroupIds(pid: string): Map<string, string> {
  const ids = new Map<string, string>()
  for (const includeTerminal of [true, false]) {
    const nodes = projectStore.getCachedGroupTree(pid, includeTerminal)
    for (const group of (nodes && buildExplorerProject(nodes, projectNodeId(pid))?.groups) || []) {
      for (const flow of group.flows) ids.set(flow.id, group.id)
    }
  }
  return ids
}

function save() {
  if (!saving || closing) return
  const pid = projectId.value
  if (pid === null) {
    projectStore.clearDesignerSession()
    return
  }
  const groupOf = flowGroupIds(pid)
  const selection = explorerSelection.value
  const snapshot: DesignerSessionSnapshot = {
    v: 1,
    projectId: pid,
    explorer: { selection: selection ? { kind: selection.kind, id: selection.id } : null, expandedGroupIds: [...explorerExpanded.value] },
    tabs: center.state.tabs.map((tab) => ({ flowId: tab.flowId, name: tab.name, groupId: groupOf.get(tab.flowId) ?? null })),
    activeFlowId: center.state.activeFlowId,
    leftMode: layout.activeLeftMode,
    rightTool: layout.activeRightTool,
  }
  // the run result watches of the open Flows and the results shown in them (only when any); a
  // restore still waiting keeps the saved ones of the Flows it has not brought back yet.
  const open = new Set(snapshot.tabs.map((tab) => tab.flowId))
  const results = runResult.persisted()
  let runWatches = results.watches.filter((entry) => open.has(entry.flowId))
  let runSeen = results.seen.filter((entry) => open.has(entry.flowId))
  if (restoring && restoring.pid === pid) {
    runWatches = [...runWatches, ...restoring.target.runWatches.filter((entry) => !runWatches.some((w) => w.flowId === entry.flowId))]
    runSeen = [...runSeen, ...restoring.target.runSeen.filter((entry) => !runSeen.some((w) => w.flowId === entry.flowId))]
  }
  if (runWatches.length > 0) snapshot.runWatches = runWatches.map((entry) => ({ ...entry }))
  if (runSeen.length > 0) snapshot.runSeen = runSeen.map((entry) => ({ flowId: entry.flowId, keys: [...entry.keys] }))
  // A restore still waiting: what it has not confirmed stays for the next entry, except what the user changed.
  const run = restoring
  if (run && run.pid === pid) {
    noteUserChanges(run)
    const { target, touched, closed } = run
    const pending: NonNullable<DesignerSessionSnapshot['pending']> = {
      tabs: target.tabs.filter((tab) => !closed.has(tab.flowId)),
      explorer: {
        selection: touched.has('selection') ? null : target.selection,
        expandedGroupIds: touched.has('expanded') ? [] : target.expandedGroupIds,
      },
    }
    if (!touched.has('tabs') && !touched.has('active')) pending.activeFlowId = target.activeFlowId
    if (!touched.has('left')) pending.leftMode = target.leftMode
    if (!touched.has('right')) pending.rightTool = target.rightTool
    snapshot.pending = pending
  }
  projectStore.writeDesignerSession(snapshot)
}

// Every change of a restorable item (tab names included) is saved; while a restore waits, only from the user's first
// change on.
watch(
  () => JSON.stringify([projectId.value, screenItems(), center.state.tabs.map((tab) => tab.name), runResult.persisted()]),
  () => {
    const run = restoring
    if (run && run.pid === projectId.value) {
      noteUserChanges(run)
      if (!saving && run.touched.size === 0) return
      saving = true
    }
    save()
  },
)

// Display archive: toolbar and clicked-row menu share this action. Server rechecks under its Flow guard.
const archiveState = ref<FlowArchiveState | null>(null)
let archiveReadSeq = 0
// v02test.0083: only a Flow actually running (or stopping) keeps the toolbar's Archive off on the client; a paused,
// stopped or never-run Flow follows the server's `eligible` alone.
function archiveRunActiveFor(flowId: string): boolean {
  const phase = center.state.activeFlowId === flowId
    ? runPhase.value : runPhaseOf(center.runStatus(flowId).run?.status)
  return phase === 'running' || phase === 'stopping' || center.state.runs[flowId]?.action === 'stop'
}
const archiveRunActive = computed(() => {
  const flowId = center.state.activeFlowId
  return flowId !== null && archiveRunActiveFor(flowId)
})
// F83-5: the same text the project tree's right-click Archive item shows (one shared rule).
const archiveReason = computed(() => flowArchiveReason(archiveState.value, archiveRunActive.value, t, te))
async function refreshArchiveState() {
  const flowId = center.state.activeFlowId
  const seq = ++archiveReadSeq
  archiveState.value = null
  if (!flowId) return
  try {
    const state = await projectStore.readFlowArchive(flowId)
    if (seq === archiveReadSeq && center.state.activeFlowId === flowId) archiveState.value = state
  } catch { /* Fail closed; a run change, tree event or reopening retries. */ }
}
watch(() => [center.state.activeFlowId, center.activeRunStatus.value.run?.runId,
  center.activeRunStatus.value.run?.status, center.activeRunStatus.value.run?.idleReason,
  center.activeRunStatus.value.run?.lastEventSeq], () => { void refreshArchiveState() }, { immediate: true })

async function changeArchive(flowId: string, archived: boolean) {
  const pid = projectId.value
  if (!pid || projectStore.archiveBusy[flowId]) return
  try {
    if (archived && archiveRunActiveFor(flowId)) return
    const result = await projectStore.setFlowArchived(pid, flowId, archived)
    if (projectId.value !== pid) return
    center.setFlowArchived(flowId, result.archived)
    // Supersede any tree read started before this change; it must not unlock the archived Flow.
    await refreshArchiveTree(pid)
  } catch {
    menuToast(() => t('gui.designer.archive.failed'), 'warning')
    void refreshArchiveState()
  }
}
// v02test.0083: a Flow that is not completed (`completed === false`, or absent) is archived only after one confirmation.
const archiveConfirmFlowId = ref<string | null>(null)
async function archiveCompleted(flowId: string): Promise<boolean> {
  if (center.state.activeFlowId === flowId && archiveState.value) return archiveState.value.completed
  return (await projectStore.readFlowArchive(flowId)).completed
}
async function archiveFlow(flowId: string) {
  if (archiveRunActiveFor(flowId)) return
  let completed: boolean
  try { completed = await archiveCompleted(flowId) } catch {
    menuToast(() => t('gui.designer.archive.failed'), 'warning')
    return
  }
  if (completed) await changeArchive(flowId, true)
  else archiveConfirmFlowId.value = flowId
}
function confirmArchive() {
  const flowId = archiveConfirmFlowId.value
  archiveConfirmFlowId.value = null
  if (flowId) void changeArchive(flowId, true)
}
function archiveActiveFlow() {
  const flowId = center.state.activeFlowId
  if (flowId && archiveState.value?.eligible && !archiveRunActive.value) void archiveFlow(flowId)
}

let archiveEvents: (() => void) | null = null
let archiveTreeSeq = 0
async function refreshArchiveTree(pid: string) {
  const seq = ++archiveTreeSeq
  // Lock immediately on another session's event, before the authoritative tree read.
  for (const tab of center.state.tabs) center.setFlowArchived(tab.flowId, null)
  projectStore.invalidateGroupTree(pid)
  explorerRefreshToken.value += 1
  try {
    const nodes = await projectStore.fetchGroupTree(pid, { includeTerminal: true, includeArchived: true, force: true })
    if (seq !== archiveTreeSeq || projectId.value !== pid) return
    const flows = new Map(nodes.filter((n) => n.kind === 'group').map((n) => [n.id, n]))
    for (const tab of [...center.state.tabs]) {
      const flow = flows.get(tab.flowId)
      if (flow) {
        center.setFlowArchived(tab.flowId, !!flow.archivedAt)
        renameFlowTab(pid, tab.flowId, flow.title || flow.label)
      }
      else {
        center.closeFlow(tab.flowId)
        projectStore.forgetRecentFlow(tab.flowId)
      }
    }
  } catch { /* A failed read cannot remove tabs or recent entries. */ }
  void refreshArchiveState()
}
watch(projectId, (pid) => {
  archiveEvents?.()
  archiveEvents = null
  archiveTreeSeq += 1
  if (pid) {
    if (projectStore.recentFlows.some((flow) => flow.projectId === pid)) void refreshArchiveTree(pid)
    archiveEvents = projectStore.subscribeProjectEvents(pid, {
      events: ['group_view_refresh'],
      event: () => { void refreshArchiveTree(pid) },
      resync: () => { void refreshArchiveTree(pid) },
    })
  }
}, { immediate: true })
onBeforeUnmount(() => { archiveEvents?.(); archiveReadSeq += 1; archiveTreeSeq += 1 })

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

function explorerGroup(pid: string, groupId: string) {
  const shown = explorerProject(pid)?.groups.find((group) => group.id === groupId)
  if (shown) return shown
  // v02gui.0027: an archived Group is only in the "아카이브 포함" tree the Explorer may be showing.
  const withArchived = projectStore.getCachedGroupTree(pid, false, true)
  return (withArchived ? buildExplorerProject(withArchived, projectNodeId(pid))?.groups.find((group) => group.id === groupId) : null) ?? null
}

/**
 * v02gui.0012: Flows whose id changed with a Group identifier change. Each open tab closes under its old id (that id
 * no longer exists on the server) and opens under the new one with the same name, in the same order; the tab that
 * was active stays active.
 */
function followRenamedFlowTabs(pid: string, renamed: Record<string, string>) {
  const moved = center.state.tabs.filter((tab) => renamed[tab.flowId])
  if (!moved.length) return
  const active = center.state.activeFlowId
  for (const tab of moved) {
    center.closeFlow(tab.flowId)
    center.openFlow({ projectId: pid, flowId: renamed[tab.flowId], flowName: tab.name })
  }
  const nextActive = active !== null ? (renamed[active] ?? active) : null
  if (nextActive !== null && center.state.tabs.some((tab) => tab.flowId === nextActive)) center.activateFlow(nextActive)
}

/** A renamed Flow's open tab takes the new name through the Center's open path; the active tab stays the active one. */
function renameFlowTab(pid: string, flowId: string, name: string) {
  if (!center.state.tabs.some((tab) => tab.flowId === flowId)) return
  const active = center.state.activeFlowId
  center.openFlow({ projectId: pid, flowId, flowName: name })
  if (active !== null && active !== flowId) center.activateFlow(active)
}

function menuToast(message: string | (() => string), tone: 'success' | 'warning' | 'danger') {
  toastSeq += 1
  const text = typeof message === 'function' ? message : () => message
  toasts.value = [...toasts.value.slice(-2), { id: `menu-${toastSeq}`, text, tone, duration: 4000 }]
}

/** v02gui.0027: the Group's module key — the Explorer's, else from its tree node id (`module:{project}:{key}`). */
function groupModuleName(pid: string, groupId: string): string | null {
  const known = explorerGroup(pid, groupId)?.moduleName
  if (known) return known
  const prefix = `module:${pid}:`
  return groupId.startsWith(prefix) && groupId.length > prefix.length ? groupId.slice(prefix.length) : null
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
  explorerRefreshToken.value += 1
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
    const group = explorerGroup(pid, groupId)
    if (!group) return { ok: false, refusal: { reason: 'not_found', status: null, code: null } }
    const result = await attempt(() => projectStore.renameGroup(pid, group.moduleName, title, identifier))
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
      explorerRefreshToken.value += 1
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
    explorerRefreshToken.value += 1
    return { ok: true, value: undefined }
  },
  renameFlow: async (pid, _groupId, flowId, title) => {
    const result = await attempt(() => projectStore.renameFlow(pid, flowId, title))
    if (result.ok) {
      projectStore.renameRecent('flow', flowId, title)
      renameFlowTab(pid, flowId, title)
      explorerRefreshToken.value += 1
    }
    return result
  },
  disposeFlow: async (pid, _groupId, flowId, reason) => {
    const result = await attempt(() => projectStore.disposeFlow(pid, flowId, reason))
    if (result.ok) {
      projectStore.forgetRecentFlow(flowId)
      // The disposed Flow's open tab and Canvas close through the Center's own close (its pending saves included).
      center.closeFlow(flowId)
      explorerRefreshToken.value += 1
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
    archiveFlow,
    restoreFlow: (flowId) => changeArchive(flowId, false),
  },
  projectGitEnabled: (pid) => projectStore.knownGitEnabled?.[pid],
  copyDocumentId: (docId) => { void copyToClipboard(docId) },
  openFlowBaseBranch: (pid, flowId) => {
    if (projectId.value === pid) flowBaseTarget.value = { projectId: pid, flowId }
  },
  openGroupCreate: () => onTopCommand('group.new'),
  openFlowCreate: (groupId) => {
    if (!projectId.value) return
    flowCreateGroup.value = groupId
    dialog.value = 'flow-new'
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
