// the run buttons run the Flow on the server. Next Step / Run All / Stop go to
// the Center session (center/run/flowRunControl.ts: start or resume, one step, stop); the buttons' state
// (`top.runMode`) and the Toolbar's run dot follow the run the session read back, never the click alone.
// A refused run shows one short toast (its reason in plain words, no code); nothing else is written.
//
// the run buttons follow the open Flow's run phase (idle / running / paused / stopping) and
// each sends one command to the Center session — Next Step / Run All (step / full), Pause, Resume, Stop; Rerun is never
// available. The band shows the run's status, command, idle reason and executions. The 0061 refusals whose wording is
// the server's (graph_run_locked, graph_git_required, …) show the server's message in the same toast. While the Flow's
// run locks it, the Conversation's AI source access mode cannot change (`sourceLocked`, WP answer 2) — its messages
// and read use stay as they are; the Canvas / Inspector lock is the Center session's, a separate rule.
//
// the density (wide / normal / narrow / freeform) is how finely a card drag moves: the
// Toolbar radios and the View menu set the one value (`top.density`, screen state only), and its move step
// (DENSITY_MOVE_STEP) goes to the Canvas, which applies it to the drags that follow — one card or the dragged
// selection alike. Choosing a density moves no card, saves nothing, adds no undo entry, changes no zoom and
// neither starts nor stops auto-layout.
//
// a stopped run with cards approved meanwhile shows "Stopped · Next card: N waiting" in the band.
// Refused run commands, [승인] and Hold are toasts (useShellToasts.ts).
import { computed, type ComputedRef, type Ref } from 'vue'
import type { DesignerCenterSession } from '../center/designerCenterSession'
import type { ExplorerSelection } from '@/features/project/explorer/projectExplorerTree'
import {
  DENSITY_MOVE_STEP,
  isMenuCommandEnabled,
  runBandView,
  runButtonPhase,
  runCommandHold,
  zoomPercent,
  type DesignerDensity,
  type DesignerMenuTargets,
  type DesignerTopState,
  type DesignerWindowPanel,
  type DesignerWindowState,
  type DesignerWindowTab,
} from '../top/designerTop'
import { leftFolded, rightFolded, shownLeftMode, shownRightTool, type DesignerLayoutState } from './designerLayout'
import { DESIGNER_TAB_KEYS, hiddenTabs } from '@/core/display/designerViewSettings'
import { flowAiActivity, NO_FLOW_AI_ACTIVITY } from '@/features/notifications/flowAiActivity'

export interface DesignerTopBandDeps {
  readonly center: DesignerCenterSession
  readonly top: DesignerTopState
  readonly layout: DesignerLayoutState
  readonly projectId: ComputedRef<string | null>
  readonly hasWorkTarget: ComputedRef<boolean>
  readonly explorerSelection: Ref<ExplorerSelection>
  /** The server's "no" for [실행] in this project (null: allowed, or not answered yet). */
  readonly runRefusal: ComputedRef<unknown>
  /** A project's display name, or null while it is not known (the bell's rows name their project). */
  readonly projectNameOf: (projectId: string) => string | null
}

export function useDesignerTopBand(deps: DesignerTopBandDeps) {
  const { center, top, layout, projectId, hasWorkTarget, explorerSelection, runRefusal, projectNameOf } = deps
  // the run buttons follow the server run of the open Flow (the Center
  // session's): its phase decides which two show; while a command is answered every run button waits (`runBusy`).
  // the phase and the band follow the session's confirmed run status (the run read, else the Canvas read's);
  // until it is confirmed no run command is available (`runUnknown`).
  const runPhase = computed(() => {
    if (!center.canRun) return top.runPhase
    // Show the pending Stop immediately; the existing action guard prevents duplicate requests.
    if (center.activeRun.value?.action === 'stop') return 'stopping'
    // an idle run an AI answers for offers Pause / Stop as a running run does (`runButtonPhase`).
    return runButtonPhase(center.activeRunStatus.value.run)
  })
  // The band: status, command, idle reason, executions and the cards waiting for the next command (O1 §4-2's place).
  const runBand = computed(() => (hasWorkTarget.value ? runBandView(center.activeRunStatus.value.run) : null))
  // the AIs working in the open Flows (each tab's run as read) — the bell's progress mark
  // and the run tab's "<card name> · Q Answer" rows. A sample source (no server run) tells none.
  const flowActivity = computed(() => (center.canRun
    ? flowAiActivity(center.state.tabs.map((tab) => ({ flowId: tab.flowId, flowName: tab.name,
      projectId: tab.projectId, projectName: projectNameOf(tab.projectId), run: center.runStatus(tab.flowId).run })))
    : NO_FLOW_AI_ACTIVITY))
  // WP answer 2: the Conversation's source access mode waits while the open Flow's run is locked — and while
  // its run status is not confirmed (the session's `unknown` lock). Messages, viewing, panning and zooming go on.
  const sourceLocked = computed(() => hasWorkTarget.value && center.activeRunMarks.value.lock !== null)
  // Archive and unknown locks restrict editing but do not indicate an active Flow run.
  const flowRunning = computed(() => hasWorkTarget.value && center.activeRunMarks.value.lock === 'run')

  // The Toolbar shows the zoom the active Canvas last reported (100% before it reports one).
  const zoom = computed(() => zoomPercent(center.activeView.value?.viewport?.zoom))

  // Inspector and Minimap have no hide state yet, so the Window menu shows them as displayed.
  // a panel whose tabs are all turned off (Preferences › Show tab) is folded and shows as hidden; the tab shown is
  // the chosen one unless that one is turned off; the turned-off tabs' rows are unavailable.
  const windowState = computed<DesignerWindowState>(() => ({
    panels: { left: !leftFolded(layout), right: !rightFolded(layout), inspector: true, minimap: true },
    activeTabs: [shownLeftMode(layout.activeLeftMode, hiddenTabs), shownRightTool(layout.activeRightTool, hiddenTabs)].filter((tab) => !hiddenTabs[tab]),
    hiddenTabs: DESIGNER_TAB_KEYS.filter((tab) => hiddenTabs[tab]),
  }))

  // A panel with every tab turned off stays folded: there is nothing to show in it.
  function onTogglePanel(panel: DesignerWindowPanel) {
    if (panel === 'left') {
      if (layout.leftTabsOff !== true) layout.leftCollapsed = !layout.leftCollapsed
    } else if (panel === 'right') {
      if (layout.rightTabsOff !== true) layout.rightCollapsed = !layout.rightCollapsed
    }
  }

  // A tab move opens its panel when hidden, then switches to that tab. A tab turned off in the Preferences
  // window is not moved to (its Window menu row is unavailable; a link that asks for it does nothing).
  function onShowTab(tab: DesignerWindowTab) {
    if (hiddenTabs[tab]) return
    // the left Dock shows the Project Explorer only, so no tab move puts 'file' into the layout state.
    if (tab === 'file') return
    if (tab === 'project') {
      layout.leftCollapsed = false
      layout.activeLeftMode = tab
    } else {
      layout.rightCollapsed = false
      layout.activeRightTool = tab
    }
  }

  const menuTargets = computed<DesignerMenuTargets>(() => ({
    project: projectId.value !== null,
    group: explorerSelection.value?.kind === 'group',
    flow: hasWorkTarget.value,
    // as shown: a click still waits for / is refused by the archive answer (runFlow → settle).
    readOnly: !!center.state.activeFlowId && center.isFlowShownReadOnly(center.state.activeFlowId),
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
    // an AI holds a question of the open Flow's idle / paused run — Next Step / Run All / Resume wait.
    runHold: center.canRun && runCommandHold(center.activeRunStatus.value.run),
    // Next Step / Run All run the shown subflow alone, and it cannot be run now.
    runShut: center.activeRunShut?.value === true,
    // alignment (2+) / equal distribution (3+) need that many selected cards.
    selectedCount: center.activeView.value?.selectedNodeIds.length ?? 0,
    canPaste: center.state.activeFlowId !== null && center.canPaste(center.state.activeFlowId),
  }))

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

  return { runPhase, runBand, flowActivity, sourceLocked, flowRunning, zoom, windowState, onTogglePanel, onShowTab, menuTargets, onZoomSelect, onDensity, moveStep }
}
