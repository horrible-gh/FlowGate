// The project store's stateless pass-throughs, moved out of store.ts: the Flow worktree's source commands and the
// Designer's Flow file / Git / Canvas / Graph / run loaders and event subscriptions. They hold no store state, so
// useProjectStore (store.ts) only re-exposes them; callers keep reaching them through the store.
import type {
  BaseFileDiff,
  FlowAiActivity,
  FlowCanvas,
  FlowCanvasLayoutInput,
  FlowCanvasLayoutResult,
  FlowCanvasTitleState,
  FlowChangeSet,
  FlowFileDiff,
  FlowFileTree,
  FlowGitExecution,
  FlowGraphConfirmResult,
  FlowGraphDefinition,
  FlowGraphDraftInput,
  FlowGraphDraftSaveResult,
  FlowGraphValidation,
  FlowRun,
  FlowRunTimeMachine,
  FlowSubflowEditResult,
  MergeReviewFileDiff,
  ProjectGitStatus,
  SourceDownload,
  SourceMutationRefusal,
  SourceUploadResult,
} from './types'
import {
  createSourceEntry as createSourceEntryApi,
  deleteSourceEntry as deleteSourceEntryApi,
  downloadSourceEntry as downloadSourceEntryApi,
  fetchBaseFileDiff,
  fetchFlowAiActivity,
  fetchFlowChangeSet,
  fetchFlowFileDiff,
  fetchFlowFileTree,
  fetchFlowGitExecution,
  fetchMergeReviewFileDiff,
  fetchProjectGitStatus,
  fetchSourceFileSize,
  fetchSourceFileText,
  sourceMutationRefusal,
  suggestProjectSlug,
  uploadSourceFiles as uploadSourceFilesApi,
} from './api'
import { deleteFlowDocument as deleteFlowDocumentApi, fetchFlowCanvas, nodeTitleSave, saveFlowCanvasLayout as saveFlowCanvasLayoutApi } from './flowCanvasApi'
import {
  confirmFlowGraphRevision as confirmFlowGraphRevisionApi,
  fetchFlowGraph,
  moveFlowCards as moveFlowCardsApi,
  removeFlowSubflow as removeFlowSubflowApi,
  saveFlowGraphDraft as saveFlowGraphDraftApi,
  setFlowLineMainline as setFlowLineMainlineApi,
  validateFlowGraphDraft as validateFlowGraphDraftApi,
} from './flowGraphApi'
import {
  fetchCurrentFlowRun,
  pauseFlowRun as pauseFlowRunApi,
  resumeFlowRun as resumeFlowRunApi,
  type FlowRunAnswer,
  startFlowRun as startFlowRunApi,
  stopFlowRun as stopFlowRunApi,
  timeMachineFlowRunNode as timeMachineFlowRunNodeApi,
  type FlowRunCommand,
} from './flowRunApi'
import { fetchFlowCommandResult, type FlowCommandResult } from './commandResultApi'
import { subscribeFlowCanvasChanges as subscribeFlowCanvasChangesApi, type FlowCanvasChangeHandlers } from './flowCanvasEvents'
import {
  isProjectStreamOpen as isProjectStreamOpenApi,
  subscribeProjectEvents as subscribeProjectEventsApi,
  type ProjectEventSubscription,
} from './projectEvents'

export function createSourceEntry(projectId: string, flowId: string, kind: 'folder' | 'file', parentPath: string, name: string): Promise<void> {
  return createSourceEntryApi(projectId, flowId, kind, parentPath, name)
}

export function downloadSourceEntry(projectId: string, flowId: string, kind: 'folder' | 'file', path: string, fallbackName: string): Promise<SourceDownload> {
  return downloadSourceEntryApi(projectId, flowId, kind, path, fallbackName)
}

export function uploadSourceFiles(projectId: string, flowId: string, targetPath: string, files: readonly File[]): Promise<SourceUploadResult> {
  return uploadSourceFilesApi(projectId, flowId, targetPath, files)
}

export function deleteSourceEntry(projectId: string, flowId: string, kind: 'folder' | 'file', path: string): Promise<void> {
  return deleteSourceEntryApi(projectId, flowId, kind, path)
}

/** What a refused command (or a failed read) means on screen: the api.ts classification (never the server's text). */
export function sourceRefusal(error: unknown): SourceMutationRefusal {
  return sourceMutationRefusal(error)
}

/** The existing identifier suggestion (POST /slug/romanize) for a Group key. */
export function suggestSlug(text: string): Promise<string | null> {
  return suggestProjectSlug(text)
}

// Flow file context. The Designer File Explorer reaches the
// project Git status and the active Flow's tree / Base-relative changes / diff / AI
// activity only through these loaders, so features/designer owns no API or store of its
// own. They are stateless on purpose: Flow-scoped staleness (seq guard, scope switch) is
// the consumer's concern, the Dialog's `requestEpoch` must not gate them, and duplicate
// in-flight GETs are already coalesced by `@shared/api`.
export function loadProjectGitStatus(projectId: string): Promise<ProjectGitStatus | null> {
  return fetchProjectGitStatus(projectId)
}

export function loadFlowFileTree(projectId: string, groupId: string): Promise<FlowFileTree> {
  return fetchFlowFileTree(projectId, groupId)
}

export function loadSourceFileSize(projectId: string, groupId: string, path: string): Promise<number | null> {
  return fetchSourceFileSize(projectId, groupId, path)
}

export function loadSourceFileText(projectId: string, groupId: string, path: string): Promise<string> {
  return fetchSourceFileText(projectId, groupId, path)
}

export function loadFlowChanges(
  projectId: string,
  groupId: string,
  options: { base?: string; against?: 'work_base' } = {},
): Promise<FlowChangeSet> {
  return fetchFlowChangeSet(projectId, groupId, options)
}

export function loadFlowFileDiff(
  projectId: string,
  groupId: string,
  path: string,
  options: { base?: string; ref?: string; against?: 'work_base'; merged?: boolean } = {},
): Promise<FlowFileDiff> {
  return fetchFlowFileDiff(projectId, groupId, path, options)
}

export function loadFlowAiActivity(groupId: string, options?: { conflictProgress?: boolean; conflictResolve?: boolean }): Promise<FlowAiActivity> {
  return fetchFlowAiActivity(groupId, options)
}

// the Designer's Flow tab reads each open Flow's durable Git run through this.
export function loadFlowGitExecution(groupId: string): Promise<FlowGitExecution | null> {
  return fetchFlowGitExecution(groupId)
}

// the Designer Git part's file reads. A conflict / uncommitted file is a
// Base checkout file (HEAD vs working tree); a merge review file is read from the frozen
// review candidate. Stateless like the loaders above.
export function loadBaseFileDiff(projectId: string, path: string): Promise<BaseFileDiff> {
  return fetchBaseFileDiff(projectId, path)
}

export function loadMergeReviewFileDiff(groupId: string, mergeId: number, path: string): Promise<MergeReviewFileDiff> {
  return fetchMergeReviewFileDiff(groupId, mergeId, path)
}

// the Designer Canvas Graph loader / saver. Stateless like
// the loaders above: per-Flow staleness and save batching belong to the Center session.
export function loadFlowCanvas(flowId: string, view?: string, collapse?: readonly string[], subflow?: string | null): Promise<FlowCanvas> {
  return fetchFlowCanvas(flowId, view, collapse, subflow)
}

export function saveFlowCanvasLayout(flowId: string, input: FlowCanvasLayoutInput): Promise<FlowCanvasLayoutResult> {
  return saveFlowCanvasLayoutApi(flowId, input)
}

// one card's title save; the version order of what is shown is the Center's.
export function saveFlowNodeTitle(flowId: string, nodeKey: string, title: string): Promise<FlowCanvasTitleState> {
  return nodeTitleSave(flowId, nodeKey, title)
}

// an orphan empty document card's delete (the server's document delete).
export function deleteFlowDocument(docId: string): Promise<void> {
  return deleteFlowDocumentApi(docId)
}

// S3+S4: the Graph definition saver. Draft batching, version
// tracking and key remapping belong to the Center session's draft editor.
export function loadFlowGraph(flowId: string): Promise<FlowGraphDefinition> {
  return fetchFlowGraph(flowId)
}

export function saveFlowGraphDraft(flowId: string, input: FlowGraphDraftInput): Promise<FlowGraphDraftSaveResult> {
  return saveFlowGraphDraftApi(flowId, input)
}

// cards into a subflow (null: out of one), and a subflow taken away with its cards.
export function moveFlowCards(flowId: string, draftVersion: number, cards: readonly string[], subflow: string | null): Promise<FlowSubflowEditResult> {
  return moveFlowCardsApi(flowId, draftVersion, cards, subflow)
}

export function removeFlowSubflow(flowId: string, draftVersion: number, nodeKey: string): Promise<FlowSubflowEditResult> {
  return removeFlowSubflowApi(flowId, draftVersion, nodeKey)
}

export function validateFlowGraphDraft(flowId: string, draftVersion: number): Promise<FlowGraphValidation> {
  return validateFlowGraphDraftApi(flowId, draftVersion)
}

export function confirmFlowGraphRevision(flowId: string, draftVersion: number, baseRevisionNo: number | null): Promise<FlowGraphConfirmResult> {
  return confirmFlowGraphRevisionApi(flowId, draftVersion, baseRevisionNo)
}

// the branch card's continuing arrow.
export function setFlowLineMainline(flowId: string, source: string, target: string | null): Promise<void> {
  return setFlowLineMainlineApi(flowId, source, target)
}

// the Graph run of a Flow. Stateless like the loaders above: which
// run the top band shows, and the "다음 단계" / "전체 실행" / "중지" sequences, belong to the Center session.
export function loadFlowRun(flowId: string): Promise<FlowRun | null> {
  return fetchCurrentFlowRun(flowId)
}

// the step / full command ("다음 단계" / "전체 실행") and Pause.
export function startFlowRun(flowId: string, mode?: FlowRunCommand, commandRequestId?: string, subflow?: string): Promise<FlowRunAnswer> {
  return startFlowRunApi(flowId, mode, commandRequestId, subflow)
}

export function pauseFlowRun(runId: string): Promise<FlowRun> {
  return pauseFlowRunApi(runId)
}

export function stopFlowRun(runId: string): Promise<FlowRun> {
  return stopFlowRunApi(runId)
}

export function resumeFlowRun(runId: string): Promise<FlowRun> {
  return resumeFlowRunApi(runId)
}

// what one step / full command did (its latest, or the one starting at `commandSeq`).
export function loadFlowCommandResult(runId: string, commandSeq?: number): Promise<FlowCommandResult> {
  return fetchFlowCommandResult(runId, commandSeq)
}

// the Graph Time Machine of a done card (its context menu); the run it answers goes to the band.
export function timeMachineFlowRunNode(runId: string, nodeKey: string): Promise<{ run: FlowRun; timeMachine: FlowRunTimeMachine }> {
  return timeMachineFlowRunNodeApi(runId, nodeKey)
}

// Other tabs' / devices' Canvas changes of one project (P0008 §8). Returns the unsubscribe.
export function subscribeFlowCanvasChanges(projectId: string, handlers: FlowCanvasChangeHandlers): () => void {
  return subscribeFlowCanvasChangesApi(projectId, handlers)
}

// any event of one project over the same shared stream as the Canvas
// (projectEvents.ts, one EventSource per project). Returns the unsubscribe.
export function subscribeProjectEvents(projectId: string, subscription: ProjectEventSubscription): () => void {
  return subscribeProjectEventsApi(projectId, subscription)
}

// whether that shared stream is open now (a connection signal then resyncs its subscribers itself).
export function isProjectStreamOpen(projectId: string): boolean {
  return isProjectStreamOpenApi(projectId)
}
