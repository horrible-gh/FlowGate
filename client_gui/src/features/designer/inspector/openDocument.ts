// ↗ Open (D#1 §9.2). Every Inspector feature opens a document through this
// one function, so where a document is shown is decided here only.
// the document opens in this tab, in its own modeless document window (MD
// Viewer, ✎ editing in the same window; features/documentWindow). The v0.1 new-tab path is gone: no
// second tab, no second sign-in, no v0.1 screen. One window per document — opening it again brings
// the open window back.
// - `view` (↗): the document as it reads.
// - `edit` (✎): straight to the window's text editor.
// a document's review·rejection history opens the same way, in its own modeless window
// (openDocumentHistory, from the history button of a document line).
// the row actions of a card line open their windows here too (openCardLineAction):
// [작성] of a line without a document opens its write window, [AI 호출] of a line with one the
// document's AI call window (§4-3). The lines written there stand for the card's lines until the Canvas read
// shows them (cardLinesWritten / settleCardLinesWritten, used by the Frame), and a line tells an AI run on its
// document (cardLineRow).
// a document's [업로드][다운로드] go through the one coordinator of the document window
// feature too: the lines draw its group (DocumentIoGroup, handed to the slot list's `io` slot), an edit request
// for a document an upload guards opens its window in the view (0068 L §2.13), and the Frame tells when the
// Designer is left or the project changes (leaveDocumentIo / forgetDocumentIo).
import type { CardDocumentContext } from '@/features/document'
import {
  DocumentIoGroup,
  documentIoForget,
  documentIoGuarded,
  documentIoLeave,
  documentAiRunning,
  openDocumentAiWindow,
  openDocumentHistoryWindow,
  openDocumentWindow,
  openReflectionResultWindow,
  openSlotWriteWindow,
  settleWrittenCardLines,
  writtenCardLines,
  type DocumentWindowMode,
} from '@/features/documentWindow'
import { isTestCardLines, testScenarioStorageSlot } from '../center/graph/testCardLines'
export { TEST_BRIEF_SLOT } from '../center/graph/testCardLines'
import QnaTab from './features/qna/QnaTab.vue'
import type { InspectorHost } from './inspectorHost'
import { inspectorCardNodeKey, type InspectorCardDocument, type InspectorTarget } from './inspectorTarget'
import { slotLineCard, type SlotLineCard } from './parts/slotStateView'

export type OpenDocumentMode = DocumentWindowMode

/** (B4) — how a document opens; without options it opens as before (following its chain). */
export interface OpenDocumentOptions {
  /**
   * That very id as history (the 「Previous document」 link): the window does not follow the document's supersede chain and is
   * read only (no edit / re-enter / recover).
   */
  readonly exact?: boolean
  /**
   * With `exact`: the target the link was pressed on (its project and Flow). The window then shows that document's
   * questions under its body — the Q&A tab's list and ↗ windows read as history (no asking, answering or AI request).
   */
  readonly target?: InspectorTarget | null
  /**
   * the card coordinates of the line the opener pressed, taken from its target
   * and that line's slot when pressed (`cardDocumentContext`). Without them the window can view but not edit — there
   * is no v1 save fallback and the current selection is never read again to fill them.
   */
  readonly card?: CardDocumentContext | null
}

/**
 * — the card coordinates of a document opened from `target`: its flow, the stored card's
 * node key and the owner slot of the line the document sits on. `ownerSlot` is the pressed line's slot when the opener
 * knows it; otherwise it is found by the document id among the target's lines. Null when the target is not a stored card
 * or no line carries the document (never guessed).
 * a test card's TS document is its Scenario (there is no instruction on a test card). The slot handed on is only
 * where the server keeps it for the document API (testScenarioStorageSlot), never how the document is shown.
 */
export function cardDocumentContext(target: InspectorTarget | null, docId: string, ownerSlot?: string | null): CardDocumentContext | null {
  const nodeKey = inspectorCardNodeKey(target)
  if (!target || !nodeKey || !docId) return null
  let slot = ownerSlot ?? target.cardDocuments.find((line) => line.docId === docId)?.slot ?? null
  if ((slot === 'scenario' || slot === 'instruction') && isTestCardLines(target.cardDocuments)) slot = testScenarioStorageSlot(target.cardDocuments, docId)
  return slot ? { projectId: target.projectId, flowId: target.flowId, nodeKey, ownerSlot: slot, openedDocId: docId } : null
}

/**
 * Opens the document in its document window: `view` (default) or straight to the editor (`edit`). While an
 * upload guards the document an edit request opens (or brings back) the window in the view.
 */
export function openDocument(docId: string, mode: OpenDocumentMode = 'view', options?: OpenDocumentOptions): void {
  if (!docId) return
  if (!options?.exact) {
    openDocumentWindow(docId, mode === 'edit' && documentIoGuarded(docId) ? 'view' : mode, { card: options?.card ?? null })
    return
  }
  const target = options.target ?? null
  // The questions of the document itself (only its project / Flow / id are read from the target).
  const aside = target ? { component: QnaTab, props: { target: { ...target, docId }, history: true } } : null
  openDocumentWindow(docId, 'view', { exact: true, aside })
}

/** the [업로드][다운로드] group of one document (a document line's `io` slot). */
export { DocumentIoGroup }

/** the Designer is left: running uploads / downloads end quietly (L). */
export function leaveDocumentIo(): void {
  documentIoLeave()
}

/** another project: what the buttons knew about documents is read again (L). */
export function forgetDocumentIo(): void {
  documentIoForget()
}

/** Opens the reflection window of the target's stored card: a join is named by its number, and its lines by their cards. */
export function openCardReflection(target: InspectorTarget): void {
  const nodeKey = inspectorCardNodeKey(target)
  if (nodeKey === null) return
  const names = target.joinCardNames
  openReflectionResultWindow({ flowId: target.flowId, nodeKey, title: target.title, heading: names?.[nodeKey] ?? null, sources: names })
}

/** The card's reflection line, for the features that show it below their own lines. */
export { default as ReflectionLine } from './features/taskCard/ReflectionLine.vue'

/** Opens the document's review history (AI reviews · rejections · AI responses) in its own window. */
export function openDocumentHistory(docId: string): void {
  if (docId) openDocumentHistoryWindow(docId)
}

/** The line of a card a row action was pressed on (what the slot list hands back). */
export interface CardLineActionLine {
  readonly name: string
  /** the key `name` was made from (UI only; see InspectorSlotView.nameKey). */
  readonly nameKey?: string | null
  readonly id?: string | null
  /** The card line (its slot) behind the row. */
  readonly cardSlot?: string | null
}

/**
 * what the card's own line (`cardSlot`) adds to a row of its documents tab (slotLineCard):
 * No document with [Create], Empty, the history number and [Invoke AI] — drawn running while an AI run works on the
 * document. Only a stored card that is not read only offers the actions.
 */
export function cardLineRow(target: InspectorTarget, row: { readonly id?: string | null; readonly empty?: boolean }, cardSlot: string): SlotLineCard {
  return slotLineCard(row, target.cardDocuments.find((line) => line.slot === cardSlot), {
    changeable: inspectorCardNodeKey(target) !== null && target.readOnly === null,
    running: documentAiRunning,
  })
}

/**
 * a row action of a card line. `write`: the line's [작성] window (nothing is made until
 * it is saved); `ai_invoke`: the document's AI call window (nothing is called until [실행]). The Flow's Canvas is
 * read again (the host's refresh-flow) after a write, after a refusal that means the line has a document now, and
 * when the AI run started there ends.
 */
export function openCardLineAction(target: InspectorTarget, line: CardLineActionLine, action: string, host: InspectorHost | null): void {
  const nodeKey = inspectorCardNodeKey(target)
  if (nodeKey === null) return
  const flowId = target.flowId
  const refresh = () => host?.request({ kind: 'refresh-flow', flowId })
  if (action === 'write') {
    const slot = line.cardSlot ?? null
    if (!slot) return
    const card = target.cardDocuments.find((item) => item.slot === slot)
    openSlotWriteWindow({
      flowId: target.flowId,
      projectId: target.projectId,
      nodeKey,
      slot,
      docType: card?.docType ?? null,
      name: line.name,
      nameKey: line.nameKey ?? null,
      cardTitle: target.title,
      nodeRunning: target.nodeRun?.status === 'open',
      written: refresh,
      reread: refresh,
    })
    return
  }
  if (action === 'ai_invoke' && line.id) {
    const docId = line.id
    openDocumentAiWindow({
      docId,
      groupId: target.flowId,
      projectId: target.projectId,
      name: line.name,
      nameKey: line.nameKey ?? null,
      title: target.cardDocuments.find((item) => item.docId === docId)?.title ?? '',
      finished: refresh,
    })
  }
}

/** the lines of the target's card written from here and not yet shown by the Canvas read. */
export function cardLinesWritten(target: InspectorTarget | null): readonly InspectorCardDocument[] {
  const nodeKey = inspectorCardNodeKey(target)
  return target && nodeKey ? writtenCardLines(target.flowId, nodeKey) : []
}

/**
 * the Canvas read of the target's card as the Inspector shows it: written lines it shows
 * now are dropped, and a line waiting to be opened (a refused [작성]) opens its document.
 */
export function settleCardLinesWritten(target: InspectorTarget | null): void {
  const nodeKey = inspectorCardNodeKey(target)
  if (target && nodeKey) settleWrittenCardLines(target.flowId, nodeKey, target.cardDocuments, (docId, slot) => openDocumentWindow(docId, 'view', { card: cardDocumentContext(target, docId, slot) }))
}


/** Open the existing AI call window for a TS, including document nodes without a card definition. */
export function openDocumentAi(docId: string, target: InspectorTarget, finished: () => void, lifecycle?: { submitting: () => boolean; rejected: () => void }): void {
  openDocumentAiWindow({ docId, groupId: target.flowId, projectId: target.projectId,
    name: target.title, title: target.cardDocuments.find((line) => line.docId === docId)?.title ?? target.title,
    finished, ...lifecycle })
}

export { reviseTs, tsOwnerOf, tsStartNewIntent, type TsBase, type TsReviseResult, type TsSubmitted } from '@/features/documentWindow'
export { useCardDocumentDecisions } from './useInspectorResource'
/** the server's refusals of changing the card's documents (✎, [작성], memos). */
export { DOCUMENT_UPDATE, documentRefusalOf, provideDocumentRefusals, useDocumentRefusals, type DocumentRefusals } from './documentRefusals'
