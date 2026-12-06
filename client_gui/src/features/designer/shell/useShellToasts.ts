// The Designer Shell's toasts. A refused run shows one short toast (its reason in plain words, no code); nothing else
// is written. The 0061 refusals whose wording is the server's (graph_run_locked, graph_git_required, …) show the
// server's message in the same toast.
//
// flowgate.v02.0056 F2-1: a refused Canvas [승인] is a toast as well (its code's sentence and the server's message;
// a refused document is named with why and the documents approved before it, and that toast stays until closed).
//
// a card's Hold is written through the card settings (features/document) the Center source is
// given (it is read with the Graph); a refused Hold 설정 / 해제 is a toast as well (with the server's message: graph_run_locked,
// graph_hold_done_node, …).
import { computed, ref, watch, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { attachmentPendingLine, runWaitText } from '@/features/ai'
import { reviewErrorOf } from '@/features/document'
import { useProjectStore } from '@/features/project'
import type { ToastHostItem } from '../../../components/ui/ToastHost.vue'
import type { DesignerCenterSession, FlowRunFailure } from '../center/designerCenterSession'
import type { V01RunOutcome } from '../center/run/v01RunControl'
import { createRunFailurePublisher, resolveSessionStorage, runErrorText as requestErrorText } from './runFailureToast'

// a toast keeps what it says as meaning — the refusal, the notice, the menu's own words —
// and its sentence is built in the current language each time it renders, so a toast still on screen (a refused
// document's stays until it is closed) follows a language switch. The server's message and the document ids it
// names stay as they were sent.
export interface ShellToast {
  readonly commandRequestId?: string | null
  readonly id: string
  readonly tone: NonNullable<ToastHostItem['tone']>
  readonly duration: number | null
  readonly text: () => string
}

/** the one short sentence of a v0.1 command that did not go (null: nothing to tell). */
export function v01RunErrorKey(outcome: V01RunOutcome): string | null {
  if (outcome.kind === 'busy') return 'gui.designer.top.run_errors.run_already_active'
  if (outcome.kind !== 'failed') return null
  const kind = reviewErrorOf(outcome.error).kind
  if (kind === 'running') return 'gui.designer.top.run_errors.run_already_active'
  if (kind === 'disposed') return 'gui.designer.top.run_errors.flow_disposed'
  if (kind === 'forbidden') return 'gui.designer.top.run_errors.flow_access_denied'
  return 'gui.designer.top.run_errors.other'
}

export function useShellToasts(center: DesignerCenterSession, projectId: Ref<string | null>) {
  const projectStore = useProjectStore()
  const { t, te } = useI18n()
  const toasts = ref<ShellToast[]>([])
  const shownToasts = computed<ToastHostItem[]>(() =>
    toasts.value.map((item) => ({ id: item.id, tone: item.tone, duration: item.duration, message: item.text() })),
  )
  let toastSeq = 0

  function dismissToast(id: string | number) {
    toasts.value = toasts.value.filter((item) => item.id !== id)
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

  // F154-7: a multi-card command that left cards out — 「삭제 N · 제외 M」 and nothing more.
  watch(
    () => center.cardEditTally.value?.seq ?? 0,
    (seq) => {
      const tally = center.cardEditTally.value
      if (!seq || !tally) return
      const { kind, done, skipped } = tally
      pushToast('card-edit', () => t(`gui.designer.center.card_menu.tally.${kind}`, { done, skipped }), 'warning', 4000)
    },
  )

  function menuToast(message: string | (() => string), tone: 'success' | 'warning' | 'danger') {
    toastSeq += 1
    const text = typeof message === 'function' ? message : () => message
    toasts.value = [...toasts.value.slice(-2), { id: `menu-${toastSeq}`, text, tone, duration: 4000 }]
  }

  /** One more toast (id `<prefix>-<seq>`); the oldest of more than three goes. */
  function pushToast(prefix: string, text: () => string, tone: ShellToast['tone'], duration: number | null) {
    toastSeq += 1
    toasts.value = [...toasts.value.slice(-2), { id: `${prefix}-${toastSeq}`, text, tone, duration }]
  }

  return { toasts, shownToasts, dismissToast, tellRunWait, menuToast, pushToast }
}
