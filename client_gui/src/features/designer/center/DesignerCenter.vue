<template>
  <!-- Designer Center: Flow Tabs over the Canvas area. The
       Canvas area shows exactly one of: Graph loading / Graph error / Canvas, and stays empty
       (no guidance text — the earlier change) while no Flow is open.
       User actions become Center session actions; this part knows nothing about Vue Flow.
       S3+S4: the Canvas's structure edits go to the session's draft actions.
       Revert / verification / Run are toolbar tools. No
       Edit / Finish editing — a Flow that already ran is edited right on the Canvas (the session picks
       what it shows). Nothing is laid over the Canvas — no saving / refused-save /
       Verification note (the edit note is gone); a refused save reads the Flow again by itself, and the
       problems a Verification or a refused Run reported only mark their cards / lines on the Canvas.
       the session's [선택] mode and the Flow's whole Selection go to the
       Canvas, and the Selection it reports in that mode comes back to the session. a
       drop of one card or of the selection goes to the session as one move (one undo entry).
       the density's move step (`move-step`, the Shell's) goes to the Canvas.
       a card's [승인] goes to the session (approveNode); its refusal is the run band's toast.
       the Canvas is editable only while the Flow's run does not lock it (the session's run marks:
       running / paused / stopping); the marks also draw the lock note, the protected lines and the running lines. A
       card's Merge conflict asks the Shell for the Git tool panel (`show-tool`), where the conflict session is resolved.
       a card's context menu is the session's (cardMenu / chooseCardMenu: Set / release Hold,
       Rewind), and the Graph Time Machine's confirmation and outcome are the session's dialog (timeMachine).
       (B1): a card title is no longer edited on the Canvas — the Inspector header saves it through the
       session (saveNodeTitle, wired by the Center column).
       the tabs also show their Flow's archive state (the last answered one, so a re-read does not
       flicker) and the run / chat ends seen while another tab was active (useFlowTabMarks: per Project in the browser,
       cleared when the tab is activated or closed). -->
  <div class="designer-center" data-test="designer-center">
    <!-- the Flow tabs follow the Panel font size (on top of All, which the Designer root carries). -->
    <FlowTabStrip
      :style="areaZoomStyle('panel')"
      :tabs="center.state.tabs"
      :active-flow-id="center.state.activeFlowId"
      :run-states="tabRunStates"
      :chat-states="tabChatStates"
      :terminal-states="flowTerminalUi.openFlows"
      :archived="tabArchived"
      :run-ends="tabRunEnds"
      :chat-ends="tabChatEnds"
      :conflicts="tabConflictMarks"
      :git-activity="gitTabActivity"
      @activate="center.activateFlow"
      @close="center.closeFlow"
      @reorder="center.moveFlow"
    />
    <!-- the Canvas cards are left to the Canvas zoom — this area undoes the Designer's All font size zoom. -->
    <div class="designer-center-canvas-area" :style="unzoomStyle()">
      <template v-if="activeTab">
        <LoadingState
          v-if="!load || load.status === 'loading'"
          :label="t('gui.designer.center.graph_loading')"
          data-test="designer-canvas-loading"
        />
        <ErrorState
          v-else-if="load.status === 'error'"
          :title="t('gui.designer.center.graph_load_failed')"
          :message="load.message || undefined"
          data-test="designer-canvas-error"
        >
          <template #action>
            <Button size="sm" data-test="designer-canvas-retry" @click="center.retryGraph(activeTab.flowId)">
              {{ t('gui.designer.center.retry') }}
            </Button>
          </template>
        </ErrorState>
        <FlowCanvas
          v-else
          :key="shownCanvas"
          :canvas-key="shownCanvas"
          :flow-id="activeTab.flowId"
          :flow-name="activeTab.name"
          :graph="load.graph"
          :viewport="view?.viewport ?? null"
          :selected-node-id="view?.selectedNodeId ?? null"
          :selected-node-ids="view?.selectedNodeIds ?? []"
          :select-mode="center.selectMode.value"
          :view-request="center.viewRequest.value?.flowId === activeTab.flowId ? center.viewRequest.value : null"
          :placing="placing"
          :move-step="moveStep"
          @select-node="center.selectNode(activeTab.flowId, $event)"
          @select-nodes="center.selectNodes(activeTab.flowId, $event)"
          @viewport-change="center.recordViewport(activeTab.flowId, $event)"
          @viewport-commit="center.commitViewport(activeTab.flowId, $event)"
          @canvas-resize="center.recordCanvasSize($event)"
          @node-sizes="center.recordNodeSizes(activeTab.flowId, $event)"
          @nodes-move="center.moveNodes(activeTab.flowId, $event)"
          :can-drop="(nodeIds: string[], to: string | null) => center.canMoveCards(activeTab!.flowId, nodeIds, to)"
          @nodes-drop="center.moveCards(activeTab.flowId, $event.nodeIds, $event.subflow)"
          :editable="load.graph.draft?.editable === true && marks.lock === null"
          :marks="marks"
          :can-connect="(source: string, target: string) => center.checkConnection(activeTab!.flowId, source, target).ok"
          :issues="edit?.check?.issues ?? []"
          @canvas-drop="center.dropOnCanvas(activeTab.flowId, $event.transfer, $event.x, $event.y)"
          @canvas-place="emit('canvas-place', activeTab.flowId, $event.x, $event.y)"
          @cancel-placement="emit('cancel-placement')"
          @node-connect="center.connectNodes(activeTab.flowId, $event.source, $event.target)"
          @node-remove="center.removeNode(activeTab.flowId, $event)"
          @nodes-remove="center.removeNodes(activeTab.flowId, $event)"
          @card-edit="(command, nodeIds) => activeTab && onCardEdit(activeTab.flowId, command, nodeIds)"
          @edge-remove="center.removeEdge(activeTab.flowId, $event)"
          @undo="center.undoEdit(activeTab.flowId)"
          :can-approve="center.canApproveFlow(activeTab.flowId)"
          :approving-node-id="center.activeRun.value?.approving ?? null"
          @open-document="emit('open-document', activeTab.flowId, $event)"
          @node-approve="center.approveNode(activeTab.flowId, $event)"
          @node-cancel="(nodeId, attemptId) => activeTab && center.cancelGateNode(activeTab.flowId, nodeId, attemptId)"
          @node-conflict="onNodeConflict(activeTab.flowId, $event)"
          @open-subflow="center.openCanvas(activeTab.flowId, $event)"
          :card-menu="cardMenuOf"
          :holds="holds"
          :discards="discards"
          @node-menu="chooseCardMenu"
        />
        <nav v-if="subflow" class="designer-center-crumb" data-test="designer-canvas-crumb">
          <button type="button" data-test="designer-canvas-crumb-main" data-subflow-drop="" @click="center.openCanvas(activeTab.flowId, null)">{{ t('gui.designer.center.subflow.main') }}</button>
          <span aria-hidden="true">›</span>
          <b data-test="designer-canvas-crumb-name" :title="subflow.title">{{ subflow.title }}</b>
        </nav>
      </template>
    </div>
    <GraphTimeMachineDialog
      :dialog="timeMachine"
      :titles="timeMachineTitles"
      :numbers="timeMachineNumbers"
      @confirm="center.confirmTimeMachine()"
      @close="center.closeTimeMachine()"
      @open-conflict="openTimeMachineConflict"
    />
    <CardDiscardDialog
      :dialog="cardDiscard"
      :titles="cardDiscardTitles"
      @confirm="(reason: string) => center.confirmCardDiscard(reason)"
      @close="center.closeCardDiscard?.()"
    />
    <MultiCardSettingsDialog
      :dialog="multiSettings"
      :project-id="center.state.projectId"
      @apply="(values) => center.applyMultiSettings(values)"
      @close="center.closeMultiSettings()"
    />
    <SubflowCardDialog
      :dialog="center.subflowDialog?.value ?? null"
      @confirm="(name?: string) => center.confirmSubflowDialog(name)"
      @close="center.closeSubflowDialog()"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, reactive, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../../components/ui/Button.vue'
import ErrorState from '../../../components/ui/ErrorState.vue'
import LoadingState from '../../../components/ui/LoadingState.vue'
import FlowCanvas from './canvas/FlowCanvas.vue'
import type { DesignerCenterSession, FlowCardMenuKey } from './designerCenterSession'
import { useFlowChatActivity } from '@/features/conversation/flowChatActivity'
import FlowTabStrip, { type FlowTabRunState } from './FlowTabStrip.vue'
import { flowTerminalUi } from '../flowTerminal/state'
import { RUN_LOCKED_STATUSES } from './run/flowRunLock'
import { useFlowTabConflicts } from './flowTabConflicts'
import { useFlowTabMarks, type FlowTabChatEnd, type FlowTabRunEnd, type FlowTabRunFacts } from './flowTabMarks'
import { gitTabActivity, observeGitTabActivity, pruneGitTabActivity, setActiveGitTab } from './gitTabActivity'
import { cardNodeRun } from './graph/cardStateView'
import type { FlowGraphNode, FlowGraphNodeRun } from './graph/flowGraph'
import { canvasId, subflowRole } from './graph/subflow'
import { gateHeaderState } from '../inspector/features/gateCard/gateHeaderModel'
import GraphTimeMachineDialog from './run/GraphTimeMachineDialog.vue'
import CardDiscardDialog from './run/CardDiscardDialog.vue'
import MultiCardSettingsDialog from './run/MultiCardSettingsDialog.vue'
import SubflowCardDialog from './SubflowCardDialog.vue'
import { areaZoomStyle, unzoomStyle } from '@/core/display/fontScale'

const props = withDefaults(defineProps<{
  center: DesignerCenterSession
  placing?: boolean
  /** the step a card drag moves in; null = freeform. */
  moveStep?: number | null
}>(), { placing: false, moveStep: null })

const emit = defineEmits<{
  'canvas-place': [flowId: string, x: number, y: number]
  'cancel-placement': []
  /** a card's merge conflict — the Git tool panel resolves it. */
  'show-tool': [tool: 'git']
  'open-document': [flowId: string, document: import('./canvas/cardDocumentButtons').CardDocumentOpen]
}>()

const { t } = useI18n()

const activeTab = props.center.activeTab
const load = props.center.activeGraphLoad
const view = props.center.activeView
const edit = props.center.activeEdit
const marks = props.center.activeRunMarks
/** the subflow whose inside the active Flow shows, or null (the main Canvas). */
const subflow = computed(() => props.center.activeSubflow?.value ?? null)
/** each Canvas of a Flow is its own instance, so none takes over another's place and zoom. */
const shownCanvas = computed(() => canvasId(activeTab.value?.flowId ?? '', subflow.value?.key))
/** the active Flow's card context menu (the session's rules) and the item chosen in it. */
function cardMenuOf(nodeId: string) {
  return activeTab.value ? props.center.cardMenu(activeTab.value.flowId, nodeId) : []
}

/**
 * a card's merge conflict opens that card's 'merge · conflict' Inspector tab — the one window event every
 * "open this card's merge" goes through (the Center column selects the card and asks the Inspector for the tab).
 */
function openCardMerge(flowId: string, nodeKey: string) {
  window.dispatchEvent(new CustomEvent('fg:open_card_merge', { detail: { flowId, nodeKey } }))
}

/**
 * a card's merge conflict was pressed. A subflow card stands for the cards inside: the one in conflict is opened (its
 * Canvas with it), or the inside alone while no card there says so.
 */
async function onNodeConflict(flowId: string, nodeKey: string) {
  const load = props.center.state.graphs[flowId]
  const node = load?.status === 'ready' ? load.graph.nodes.find((candidate) => candidate.id === nodeKey) : undefined
  if (subflowRole(node as FlowGraphNode | undefined) !== 'card') {
    openCardMerge(flowId, nodeKey)
    return
  }
  const inside = await props.center.subflowConflict(flowId, nodeKey)
  if (inside) openCardMerge(flowId, inside)
  else props.center.openCanvas(flowId, nodeKey)
}

/**
 * the Time Machine dialog's [충돌 창 보기] — the Git tool panel opens the parked conflict session's
 * window (DesignerGitPanel listens for `fg:open_git_conflict`); the dialog closes, the operation goes on once it is resolved.
 */
function openTimeMachineConflict(mergeId: number) {
  const flowId = timeMachine.value?.flowId ?? activeTab.value?.flowId
  if (!flowId) return
  props.center.closeTimeMachine()
  emit('show-tool', 'git')
  window.dispatchEvent(new CustomEvent('fg:open_git_conflict', { detail: { groupId: flowId, mergeId } }))
}

function chooseCardMenu(nodeId: string, key: FlowCardMenuKey) {
  if (activeTab.value) props.center.chooseCardMenu(activeTab.value.flowId, nodeId, key)
}

/** the active Flow's card Holds as the session judges them (the Graph read's for every card). */
const holds = computed(() => (activeTab.value ? props.center.cardHolds(activeTab.value.flowId) : new Map<string, boolean>()))
/** the active Flow's discarded cards (greyed, "⊘ 폐기됨"). */
const discards = computed(() => (activeTab.value ? (props.center.cardDiscards?.(activeTab.value.flowId) ?? new Map<string, boolean>()) : new Map<string, boolean>()))
/**
 * every open tab's run mark — its Flow's run status when it is one the run lock names (running /
 * paused / stopping) and confirmed by a read; a status not confirmed yet shows no mark. Every opened tab reads its run
 * with its Graph, so inactive tabs are known too.
 */
/** how each Flow's last chat answer ended, as the finish event said (taken once by the marks). */
const chatFinishes: Record<string, FlowTabChatEnd> = {}
const tabChatStates = useFlowChatActivity(() => [...new Set(props.center.state.tabs.map(tab => tab.projectId))], () => props.center.state.tabs.map(tab => tab.flowId),
  (flowId, failed) => { chatFinishes[flowId] = failed ? 'failed' : 'done' })
// Read the same current gate and integration facts as the Canvas, for every open Flow.
const tabConflicts = computed(() => {
  const conflicts: Record<string, boolean> = {}
  for (const tab of props.center.state.tabs) {
    const graph = props.center.state.graphs[tab.flowId]
    if (graph?.status !== 'ready') continue
    const marks = props.center.runMarks(tab.flowId)
    conflicts[tab.flowId] = graph.graph.nodes.some((node) => {
      const runNode = marks.nodeRuns.get(node.id)
      const current = cardNodeRun(node.nodeRun as FlowGraphNodeRun | null | undefined, runNode)
      if (node.subflow?.state === 'conflict') return true
      if (node.definition?.nodeType === 'gate' && gateHeaderState(current?.gate, current).key === 'conflict_review') return true
      return (runNode && 'integrationStatus' in runNode ? runNode.integrationStatus : node.nodeRun?.integrationStatus) === 'conflict'
    })
  }
  return conflicts
})
/**
 * what the tabs show — merge conflict or AI resolving · n/m — from the Git panel's own answers
 * (the Project's git/status rows, and the AI run of the tabs that have a conflict), for every open tab. The Graph's
 * answer above still decides a tab Git has no conflict row for.
 */
const tabConflictMarks = useFlowTabConflicts({
  projectId: () => props.center.state.projectId,
  flows: () => props.center.state.tabs.map((tab) => tab.flowId),
  graphConflicts: () => tabConflicts.value,
})
const tabRunStates = computed(() => {
  const states: Record<string, FlowTabRunState> = {}
  for (const tab of props.center.state.tabs) {
    const { run, known } = props.center.runStatus(tab.flowId)
    if (known && run && RUN_LOCKED_STATUSES.includes(run.status)) states[tab.flowId] = run.status as FlowTabRunState
  }
  return states
})
/**
 * each open tab's archive state — the last one answered or set, kept while it is read again (an
 * archive event locks every tab to null for a moment), so a tab never flickers. A Group archive does not touch it.
 */
const archiveShown = reactive<Record<string, boolean>>({})
watchEffect(() => {
  const open = new Set(props.center.state.tabs.map((tab) => tab.flowId))
  for (const flowId of Object.keys(archiveShown)) if (!open.has(flowId)) delete archiveShown[flowId]
  for (const flowId of open) {
    const archived = props.center.isFlowArchived?.(flowId) ?? null
    if (archived !== null) archiveShown[flowId] = archived
  }
})
const tabArchived = computed(() => ({ ...archiveShown }))

const tabMarks = useFlowTabMarks({
  projectId: () => props.center.state.projectId,
  projectOf: (flowId) => props.center.state.tabs.find((tab) => tab.flowId === flowId)?.projectId ?? null,
  tabs: () => props.center.state.tabs.map((tab) => tab.flowId),
  activeFlowId: () => props.center.state.activeFlowId,
  runs: () => {
    const runs: Record<string, FlowTabRunFacts> = {}
    for (const tab of props.center.state.tabs) {
      const { run, known } = props.center.runStatus(tab.flowId)
      runs[tab.flowId] = { known, status: run?.status ?? null, idleReason: run?.idleReason ?? null }
    }
    return runs
  },
  chats: () => tabChatStates.value,
  chatEnd: (flowId) => {
    const end = chatFinishes[flowId] ?? null
    delete chatFinishes[flowId]
    return end
  },
})
const tabRunEnds = computed(() => {
  const ends: Record<string, FlowTabRunEnd> = {}
  for (const [flowId, mark] of Object.entries(tabMarks.marks)) if (mark.run) ends[flowId] = mark.run
  return ends
})
const tabChatEnds = computed(() => {
  const ends: Record<string, FlowTabChatEnd> = {}
  for (const [flowId, mark] of Object.entries(tabMarks.marks)) if (mark.chat) ends[flowId] = mark.chat
  return ends
})
// the shown tab keeps no Git result (the Git panel's run box says it); another tab keeps its result
// until it is activated or closed.
watch(() => props.center.state.activeFlowId, (flowId) => { setActiveGitTab(flowId ?? null) }, { immediate: true })
onUnmounted(() => setActiveGitTab(null))
watch(() => props.center.state.tabs.map((tab) => tab.flowId).join('\n'), () => {
  pruneGitTabActivity(new Set(props.center.state.tabs.map((tab) => tab.flowId)))
})
// A run goes on in the server after the Git panel lets go of it: the open tabs read it until the Center goes.
onUnmounted(observeGitTabActivity(() => props.center.state.tabs.map((tab) => tab.flowId)))
const timeMachine = props.center.timeMachine
/** the dialog's Flow's card titles by node key (its shown Graph). */
const timeMachineTitles = computed(() => {
  const flowId = timeMachine.value?.flowId
  const load = flowId ? props.center.state.graphs[flowId] : undefined
  return new Map(load?.status === 'ready' ? load.graph.nodes.map((node) => [node.id, node.title] as const) : [])
})
// the shared settings window of a multi-selection.
const multiSettings = computed(() => props.center.multiSettings.value)
/** Ctrl / Cmd + C · X · V on the Canvas (the Edit menu's paths). */
function onCardEdit(flowId: string, command: 'copy' | 'cut' | 'paste', nodeIds: readonly string[]) {
  if (command === 'paste') props.center.pasteNodes(flowId)
  else if (nodeIds.length && command === 'copy') props.center.copyNodes(flowId, nodeIds)
  else if (nodeIds.length) props.center.cutNodes(flowId, nodeIds)
}
// the card discard confirmation and its Flow's card titles.
const cardDiscard = computed(() => props.center.cardDiscard?.value ?? null)
const cardDiscardTitles = computed(() => {
  const flowId = cardDiscard.value?.flowId
  const load = flowId ? props.center.state.graphs[flowId] : undefined
  return new Map(load?.status === 'ready' ? load.graph.nodes.map((node) => [node.id, node.title] as const) : [])
})
/** the dialog's Flow's card numbers by node key, as the canvas card head shows them (cardRef.local, "#2"). */
const timeMachineNumbers = computed(() => {
  const flowId = timeMachine.value?.flowId
  const load = flowId ? props.center.state.graphs[flowId] : undefined
  const numbers = new Map<string, string>()
  if (load?.status === 'ready') for (const node of load.graph.nodes) if (node.cardRef?.local) numbers.set(node.id, node.cardRef.local)
  return numbers
})
</script>

<style scoped>
.designer-center {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* Remaining height, positioning context for the Canvas (which fills it). */
.designer-center-canvas-area {
  position: relative;
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* where the shown Canvas is: the main one › the open subflow. */
.designer-center-crumb {
  position: absolute;
  z-index: 20;
  top: 10px;
  left: 12px;
  display: flex;
  align-items: center;
  gap: 3px;
  max-width: calc(100% - 24px);
  padding: 3px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 9px;
  background: #0d1a28;
  color: var(--fg2-muted);
  font-size: 12px;
}

.designer-center-crumb button,
.designer-center-crumb b {
  height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: none;
  color: var(--fg2-status-info-fg);
  font: inherit;
  font-weight: 600;
  line-height: 26px;
  white-space: nowrap;
}

.designer-center-crumb button {
  flex: none;
  cursor: pointer;
}

.designer-center-crumb button:hover {
  background: rgba(75, 163, 255, 0.14);
}

.designer-center-crumb button[data-drop-state='ok'] {
  outline: 2px solid #b5d143;
  background: rgba(181, 209, 67, 0.14);
}

.designer-center-crumb button[data-drop-state='no'] {
  outline: 2px solid #ff6478;
}

.designer-center-crumb button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.designer-center-crumb b {
  min-width: 0;
  overflow: hidden;
  background: color-mix(in srgb, #b5d143 16%, transparent);
  color: #fff;
  text-overflow: ellipsis;
}

/* the revision notice is a strip in this column, never laid over the Canvas — the Canvas takes the
   height it leaves, so however small it is, no notice covers a card. The Canvas fills its own box (absolute,
   inset 0) — here it is a flex item instead, keeping at least 30% of the area.
   no strip tells a refused edit or line change on the Canvas any more (the refusal strip is removed). */
.designer-center-canvas-area > :deep(.flow-canvas) {
  position: relative;
  inset: auto;
  flex: 1 1 0;
  min-height: 30%;
}
</style>
