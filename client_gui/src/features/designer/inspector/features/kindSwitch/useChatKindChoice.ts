// the kind switch offered from the chat — the host of the chat's kind choice row
// (📄Requirement · 🐞Bug · Keep as is under the latest AI answer; the Conversation part draws it, `KindChoiceHost`).
//
// The row is drawn by the very rule of the Inspector's 「요구사항 ▾」 badge (kindSwitchModel.kindSwitchAvailability):
// the card is a requirement / bug root with a document, its Flow's ownership is `unassigned` or `graph` (a confirmed or
// running Flow; a v0.1 sequence shows nothing), the Flow is not read only (archived / conflict / a past revision's view),
// the group is not disposed, no AI run owns the group, and the server's judgement does not refuse the switch. The inputs are read
// as useKindSwitch reads them: the document with the judgement and the group's AI activity, and the Flow's ownership /
// view / archive from the open Canvas (the container passes them in: `flow`). A Flow the Canvas has not read shows
// nothing — its ownership is unknown, where the badge is not drawn either.
// The switch is the same PATCH root-type call (kindSwitchConvert): the card's kind only, its body as it is. Like
// useKindSwitch, the Canvas is read again after it (`refresh`, naming the switch's own id), and after a refusal that
// says the Flow moved. A refusal answers the server's code (or HTTP status) for the chat to show.
import {
  kindSwitchConvert,
  kindSwitchErrorOf,
  kindSwitchPreviewRead,
  kindSwitchRefusalKind,
  reviewActivityRead,
  type KindSwitchPreview,
  type ReviewActivity,
} from '@/features/document'
import { inspectorCardKind, inspectorReadOnly } from '../../inspectorTarget'
import { kindSwitchAvailability, kindSwitchRefreshesFlow, kindSwitchTarget, type KindSwitchKind } from './kindSwitchModel'
import { newKindSwitchId } from './useKindSwitch'

// The Shell lends the start card's menu the same switch; it reaches this feature through this one file.
export { useCardKindSwitch } from './useCardKindSwitch'

/** The open Canvas's facts about a Flow that the badge's rule reads. */
export interface ChatKindChoiceFlow {
  readonly ownership: string | null
  readonly viewMode: string | null
  /** The view shows the Flow's latest revision (InspectorTarget.viewsLatest); absent = not known to. */
  readonly viewsLatest?: boolean
  /** The Flow is read only (archived). */
  readonly archived: boolean
}

export interface ChatKindChoiceOptions {
  /** The Flow as the open Canvas has read it, or null (not open / not read yet). */
  flow(flowId: string): ChatKindChoiceFlow | null
  /** Reads the Flow's Canvas again (after a switch: with the switch's own id). */
  refresh(flowId: string, originClientId?: string): void
  /** Whether a write to the Flow may go now (its archive answer, waited for while it is read again); absent = it goes. */
  writable?(flowId: string): boolean | Promise<boolean>
}

export interface ChatKindChoiceGate {
  readonly shown: boolean
  readonly kind: KindSwitchKind | null
}

export type ChatKindChoiceOutcome = { readonly ok: true } | { readonly ok: false; readonly code: string }

const HIDDEN: ChatKindChoiceGate = { shown: false, kind: null }

/** The kind of a requirement / bug document type, or null. */
function kindOf(docType: string | null | undefined): KindSwitchKind | null {
  const type = docType?.trim().toUpperCase()
  return type === 'R' || type === 'B' ? type : null
}

/**
 * The badge's verdict for one document read: shown (visible and enabled) or not, and the card's kind. Pure: the reads
 * are made by the caller (useChatKindChoice.gate).
 */
export function chatKindChoiceGate(
  preview: KindSwitchPreview,
  flow: ChatKindChoiceFlow | null,
  activity: Pick<ReviewActivity, 'active'> | null,
): ChatKindChoiceGate {
  const docType = preview.record.typeCode
  const kind = kindOf(docType)
  if (!flow || !kind) return { shown: false, kind }
  const next = kindSwitchTarget(docType)
  // The judgement for the kind the card switches to (an answer for the other kind is not used), as useKindSwitch.
  const conversion = preview.conversion
  const judged = conversion && (conversion.targetType === null || conversion.targetType === next) ? conversion : null
  const refusal = judged?.decision === 'refused' && judged.refusal ? kindSwitchRefusalKind(judged.refusal.code) : null
  const availability = kindSwitchAvailability({
    cardKind: inspectorCardKind(docType),
    docType,
    hasDocument: true,
    ownership: flow.ownership,
    readOnly: flow.archived ? 'archived' : inspectorReadOnly(flow.ownership, flow.viewMode),
    viewsLatest: flow.viewsLatest,
    // As in useKindSwitch, an unanswered activity read does not block: the server refuses in the same state.
    aiRunning: activity?.active === true,
    groupDisposed: preview.groupDisposed,
    busy: false,
    refusal,
  })
  return { shown: availability.switch.visible && availability.switch.enabled, kind }
}

/** The code a refused switch is shown with: the server's code, else its HTTP status, else the refusal kind. */
function shownCode(error: unknown): string {
  const refused = kindSwitchErrorOf(error)
  return refused.code ?? (refused.status !== null ? `HTTP ${refused.status}` : refused.kind)
}

export function useChatKindChoice(options: ChatKindChoiceOptions) {
  // The Flow of each card the row asked about: a refused switch reads that Flow's Canvas again.
  const flowOfDoc = new Map<string, string>()

  async function gate(docId: string): Promise<ChatKindChoiceGate> {
    let preview: KindSwitchPreview
    try {
      preview = await kindSwitchPreviewRead(docId)
    } catch {
      return HIDDEN
    }
    const flowId = preview.record.groupId
    if (!flowId) return { shown: false, kind: kindOf(preview.record.typeCode) }
    flowOfDoc.set(docId, flowId)
    const flow = options.flow(flowId)
    if (!flow) return { shown: false, kind: kindOf(preview.record.typeCode) }
    let activity: ReviewActivity | null = null
    try {
      activity = await reviewActivityRead(flowId)
    } catch {
      activity = null
    }
    // The Canvas as it is now (it may have been read again meanwhile).
    return chatKindChoiceGate(preview, options.flow(flowId), activity)
  }

  async function change(docId: string, kind: KindSwitchKind): Promise<ChatKindChoiceOutcome> {
    const originClientId = newKindSwitchId()
    const known = flowOfDoc.get(docId)
    const allowed = known && options.writable ? options.writable(known) : true
    if (allowed !== true && !(await allowed)) return { ok: false, code: 'flow_read_only' }
    try {
      const result = await kindSwitchConvert(docId, kind, originClientId)
      const flowId = result.document.groupId ?? flowOfDoc.get(docId) ?? null
      if (flowId) options.refresh(flowId, originClientId)
      return { ok: true }
    } catch (error) {
      const flowId = flowOfDoc.get(docId)
      if (flowId && kindSwitchRefreshesFlow(kindSwitchErrorOf(error).kind)) options.refresh(flowId)
      return { ok: false, code: shownCode(error) }
    }
  }

  return { gate, change }
}
