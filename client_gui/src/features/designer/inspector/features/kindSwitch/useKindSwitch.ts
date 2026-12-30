// the R↔B kind switch's state and call.
// Two reads through useInspectorResource, as the header actions do: the target document's state
// (group disposed) and whether an AI run owns its Flow's group (`/ai-invoke/active`), each read
// again on its own hub events. The switch calls the existing v0.1 converter through
// `@/features/document`.
//
// In a confirmed or running Flow the judgement also refuses while AI, a test or a merge goes on or a
// question waits, so it is read again on the events that begin and end them (KIND_SWITCH_DOCUMENT_EVENTS).
//
// The converter gives the document a new doc_id and sends no event (D#2 §3.1), so after a switch
// the Flow's Canvas is read again through the Host intent `refresh-flow` (D#1 §5.7). The Center
// session then rebuilds the selection: the Node stays selected when its node_key survives, and the
// selection is cleared when it does not — on an unassigned Flow the root is a free document Node
// `doc:<doc_id>`, so the old key is gone (D#1 §10.2, D#2 §3.4). The Inspector target, its header,
// tabs and this feature all follow that recomputed selection; no other feature is called.
// A refusal is shown as a reason; the switch's own state is read again, and the Canvas too when the
// refusal says the Flow moved under it (kindSwitchRefreshesFlow). A refusal by work that is going on
// (kindSwitchWaits) is no failure to show: it locks the switch, as the judgement does, until that state is read.
//
// The answer may come after another Flow tab was activated, so `refresh-flow` names the Flow the
// switch was made in (its `flowId`): that Flow is read again at once even when its tab is not the
// active one, and no other Flow's Canvas or selection is touched (rev2).
//
// the document state is read with the server's judgement
// (kindSwitchPreviewRead): `preview` is that judgement (a number swap or a succession); a refused judgement
// disables the switch with its reason; no judgement yet blocks nothing.
// picking the other kind runs the switch at once, a number swap and a succession
// alike — no confirmation and no read awaited before the call; the server judges and runs it.
import { computed, inject, ref, shallowRef, watch, type ComputedRef, type Ref } from 'vue'
import {
  kindSwitchConvert,
  kindSwitchErrorOf,
  kindSwitchPreviewRead,
  kindSwitchRefusalKind,
  reviewActivityRead,
  type KindSwitchPreview,
  type KindSwitchPreviewJudgement,
  type KindSwitchResult,
} from '@/features/document'
import { INSPECTOR_HOST, flowWritableOf, type InspectorHost } from '../../inspectorHost'
import type { InspectorTarget } from '../../inspectorTarget'
import { inspectorEventMatches, useInspectorResource, type InspectorEventMatch } from '../../useInspectorResource'
import {
  kindSwitchAvailability,
  kindSwitchFailureKey,
  kindSwitchRefreshesFlow,
  kindSwitchTarget,
  kindSwitchWaits,
  type KindSwitchAvailability,
  type KindSwitchFailureKind,
  type KindSwitchKind,
} from './kindSwitchModel'

/**
 * Server events after which the document's state (group disposed, the judgement) is read again (D#1 §7.4): the
 * document's own, and those of the work that keeps a Flow's start card from switching — an AI run, the Graph run and
 * its cards, a test, a merge, a question.
 */
export const KIND_SWITCH_DOCUMENT_EVENTS = [
  'doc_review_status_changed', 'document_explorer_refresh',
  'ai_invoke_started', 'ai_invoke_finished', 'graph_run_status_changed', 'graph_node_state_changed',
  'test_run_started', 'test_run_finished',
  'gate_publish_job_changed', 'git_status_changed', 'git_pending_changed', 'git_finalize_done', 'git_merge_conflict', 'git_approval_job_changed',
  'qna_q_registered', 'qna_answer_registered',
] as const

/** An event of the target document, or of any work in its Flow (a question's frame names its document only). */
export const kindSwitchDocumentMatches: InspectorEventMatch = (frame, scope) =>
  inspectorEventMatches(frame, scope) || frame.groupId === scope.flowId || !!frame.docId?.startsWith(`${scope.flowId}.`)

/** Server events after which the group's AI activity is read again (D#1 §7.4). */
export const KIND_SWITCH_ACTIVITY_EVENTS = ['ai_invoke_started', 'ai_invoke_finished'] as const

/** An AI run event of any document of the target Flow (the run's frame carries its group_id). */
export const kindSwitchActivityMatches: InspectorEventMatch = (frame, scope) => frame.groupId === scope.flowId

export interface KindSwitchState {
  readonly availability: ComputedRef<KindSwitchAvailability>
  /** The kind the target switches to, or null. */
  readonly to: ComputedRef<KindSwitchKind | null>
  /** A switch is waiting for its answer (or for the state read after a refusal). */
  readonly busy: Readonly<Ref<boolean>>
  /** Message key of the last refusal for this target, or null. */
  readonly failureKey: ComputedRef<string | null>
  /** The last switch of this target that succeeded, until the Canvas moves the selection. */
  readonly done: Readonly<Ref<KindSwitchResult | null>>
  /** The server's judgement of the switch as last read, or null (not read yet / not judged). */
  readonly preview: ComputedRef<KindSwitchPreviewJudgement | null>
  /** Switches the target root to the other kind; true when the server switched it. */
  run(): Promise<boolean>
  /** Forgets the last refusal (e.g. the other kind is picked again). */
  clearFailure(): void
}

/** A new id for one switch (P0008 §1.1 format: 1~64 of [A-Za-z0-9_-]). */
export function newKindSwitchId(): string {
  const bytes = new Uint8Array(9)
  if (globalThis.crypto?.getRandomValues) globalThis.crypto.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256)
  return `kind_${[...bytes].map((b) => b.toString(36).padStart(2, '0')).join('')}`
}

/** `host`: who reads the Canvas again and answers whether the Flow is writable (the Inspector's own by default). */
export function useKindSwitch(target: () => InspectorTarget | null, host: InspectorHost | null = inject(INSPECTOR_HOST, null)): KindSwitchState {
  const writable = flowWritableOf(() => host)
  const docState = useInspectorResource<KindSwitchPreview>({
    target,
    read: kindSwitchPreviewRead,
    events: KIND_SWITCH_DOCUMENT_EVENTS,
    matches: kindSwitchDocumentMatches,
  })
  const activity = useInspectorResource({
    target,
    read: () => {
      const flowId = target()?.flowId
      return flowId ? reviewActivityRead(flowId) : Promise.reject(new Error('no target Flow'))
    },
    events: KIND_SWITCH_ACTIVITY_EVENTS,
    matches: kindSwitchActivityMatches,
  })

  const busy = ref(false)
  const failure = ref<KindSwitchFailureKind | null>(null)
  /** The work a switch was just refused for, until the document's state is read after it. */
  const waiting = ref<KindSwitchFailureKind | null>(null)
  const done = shallowRef<KindSwitchResult | null>(null)

  /**
   * Reads the Flow the switch was made in again, whichever Flow tab is active now. `originClientId`: the id the switch
   * named itself with; the Canvas event it causes carries it, and the Center reads once for both.
   */
  const readFlow = (flowId: string, originClientId?: string) =>
    host?.request(originClientId ? { kind: 'refresh-flow', flowId, originClientId } : { kind: 'refresh-flow', flowId })

  // A refusal or a finished switch belongs to the Node (and document kind) it was answered for.
  watch(
    () => `${target()?.nodeId ?? ''}\n${target()?.docId ?? ''}\n${target()?.docType ?? ''}`,
    () => {
      failure.value = null
      waiting.value = null
      done.value = null
    },
  )
  watch(docState.data, () => { waiting.value = null }, { flush: 'sync' })

  const readDocument = computed(() => {
    const read = docState.data.value
    const current = target()
    return read && current && read.record.docId === current.docId ? read : null
  })

  /** The judgement for the kind the target switches to (an answer for the other kind is not used). */
  const preview = computed<KindSwitchPreviewJudgement | null>(() => {
    const judged = readDocument.value?.conversion ?? null
    const next = kindSwitchTarget(target()?.docType)
    return judged && (judged.targetType === null || judged.targetType === next) ? judged : null
  })

  const availability = computed(() => {
    const current = target()
    const judged = preview.value
    return kindSwitchAvailability({
      cardKind: current?.cardKind ?? 'other',
      docType: current?.docType ?? null,
      hasDocument: !!current?.docId,
      ownership: current?.ownership ?? null,
      readOnly: current?.readOnly ?? null,
      viewsLatest: current?.viewsLatest === true,
      // An unanswered guard read does not block: the server refuses in the same states.
      aiRunning: activity.data.value?.active === true,
      groupDisposed: readDocument.value?.groupDisposed === true,
      // A finished switch waits for the Canvas read it asked for: the target still names the old id.
      busy: busy.value || done.value !== null,
      refusal: waiting.value ?? (judged?.decision === 'refused' && judged.refusal ? kindSwitchRefusalKind(judged.refusal.code) : null),
    })
  })

  const to = computed(() => kindSwitchTarget(target()?.docType))

  async function run(): Promise<boolean> {
    const current = target()
    const next = to.value
    if (!current?.docId || next === null || !availability.value.switch.enabled) return false
    const docId = current.docId
    const nodeId = current.nodeId
    const flowId = current.flowId
    const sameNode = () => target()?.nodeId === nodeId && target()?.docId === docId
    busy.value = true
    failure.value = null
    done.value = null
    // One id per switch: the Canvas event of this switch (when its draft cards changed) names it, so the Center reads
    // the Flow once for that event and this answer, whichever comes first. Not this tab's own Canvas id: another
    // change of this tab is told apart, and an event of a switch whose answer got lost is still read.
    const originClientId = newKindSwitchId()
    try {
      // Not sent unless the Flow's archive answer is "open" (waited for while it is read again).
      const allowed = writable(flowId)
      if (allowed !== true && !(await allowed)) return false
      const result = await kindSwitchConvert(docId, next, originClientId)
      if (sameNode()) done.value = result
      // The document has a new identity: read the Flow again (once with the switch's own Canvas event).
      readFlow(flowId, originClientId)
      return true
    } catch (error) {
      const kind = kindSwitchErrorOf(error).kind
      if (sameNode()) (kindSwitchWaits(kind) ? waiting : failure).value = kind
      if (kindSwitchRefreshesFlow(kind)) readFlow(flowId)
      await Promise.all([docState.reload(), activity.reload()])
      return false
    } finally {
      busy.value = false
    }
  }

  return {
    availability,
    to,
    busy,
    failureKey: computed(() => (failure.value ? kindSwitchFailureKey(failure.value) : null)),
    done,
    preview,
    run,
    clearFailure: () => {
      failure.value = null
    },
  }
}
