// The state of one AI run's file requests of one kind. The chat line, the list window and the detail window share it, so a
// decision on its way or a question open in one of them locks the others.
import { computed, reactive, ref, shallowRef } from 'vue'
import { saveBlob } from './attachmentLinks'
import { canAccept, canAcceptInBulk, FILE_REQUEST_TEXTS, fileRequestKind, hasFile, isAccepted, isCarriedOut, isWaiting } from './fileRequests'
import type {
  ConversationEvidenceDeleteBulk,
  FileRequest,
  FileRequestActivity,
  FileRequestApproval,
  FileRequestDecision,
  FileRequestService,
  FileRequestTarget,
} from './types'

/** Where a question is asked. */
export type FileRequestPlace = 'line' | 'list' | 'detail'
export type FileRequestPhase = 'waiting' | 'running' | 'done'

export interface FileRequestQuestion {
  place: FileRequestPlace
  decision: FileRequestDecision
  /** Asked by a bulk button; the answer goes to the bulk call. */
  bulk: boolean
  /** The requests it named when it opened; only these are decided. */
  requests: readonly FileRequest[]
  /** The changed target of an upload, to be confirmed. */
  target: FileRequestTarget | null
}

export interface FileRequestText {
  key: string
  params?: Record<string, unknown>
}

export interface FileRequestProblem {
  text: FileRequestText
  /** The one request the call decided; null for a bulk call. */
  requestId: string | null
  /** No answer came: the call may have been carried out. */
  unknown: boolean
}

// The question opens where the button was pressed, so a second click must not reach it.
const QUESTION_LOCK_MS = 400

/** Whether the decision buttons of a place are bulk buttons. They stay so when only one request is left to decide. */
export const decidesInBulk = (from: FileRequestPlace | 'row', of: readonly FileRequest[]): boolean =>
  from === 'list' || (from === 'line' && of.length > 1)

const bulkOf = (activity: FileRequestActivity): ConversationEvidenceDeleteBulk | null =>
  (activity.kind === 'evidence_deletes' ? activity.bulk ?? null : null)

export function createFileRequestGroup(first: FileRequestActivity, chat: {
  service: () => FileRequestService | null
  /** A call ended: reads the activities again, without using a read that began before. */
  reread: () => unknown
  openDetail: (requestId: string) => void
}) {
  const kind = fileRequestKind(first)
  const texts = FILE_REQUEST_TEXTS[kind]
  const activity = shallowRef(first)
  /** Requests decided here, until the next server read. */
  const answered = shallowRef<ReadonlyMap<string, FileRequest>>(new Map())
  const requests = computed(() => (activity.value.requests as readonly FileRequest[]).map((request) => answered.value.get(request.id) ?? request))
  const pending = computed(() => requests.value.filter(isWaiting))

  const selected = shallowRef<readonly string[]>([])
  const selectedPending = computed(() => pending.value.filter((request) => selected.value.includes(request.id)))
  /** What the list's buttons act on: the ticked requests, or every waiting one. */
  const scope = computed(() => (selectedPending.value.length ? selectedPending.value : pending.value))

  const sending = ref<FileRequestDecision | null>(null)
  const question = shallowRef<FileRequestQuestion | null>(null)
  const questionLocked = ref(false)
  let lockTimer: ReturnType<typeof setTimeout> | null = null
  const problem = shallowRef<FileRequestProblem | null>(null)
  /** The requests whose file is being fetched. */
  const downloading = shallowRef<readonly string[]>([])
  const downloadProblem = shallowRef<FileRequestProblem | null>(null)
  /** What the last bulk call left undone. */
  const left = shallowRef<{ skipped: number; failed: number } | null>(null)

  /** The bulk call sent here, until a server read shows it or a later one. */
  const sentBulk = shallowRef<ConversationEvidenceDeleteBulk | null>(null)
  /** The bulk call the server showed when the last one was sent: any other one read later is newer. */
  let sentOver: string | null = null
  const bulk = computed(() => sentBulk.value ?? bulkOf(activity.value))
  const running = computed(() => (bulk.value?.running ? bulk.value : null))

  const processing = computed<FileRequestDecision | null>(() => {
    if (sending.value) return sending.value
    return running.value ? (running.value.decision === 'delete' ? 'accept' : 'reject') : null
  })
  const decidable = computed(() => chat.service() !== null)
  const locked = computed(() => !decidable.value || processing.value !== null || question.value !== null)

  const phase = computed<FileRequestPhase>(() => {
    if (processing.value) return 'running'
    if (pending.value.length) return 'waiting'
    return requests.value.some(isCarriedOut) ? 'running' : 'done'
  })
  const counts = computed(() => {
    const count = (status: string) => requests.value.filter((request) => request.status === status).length
    return {
      accepted: requests.value.filter(isAccepted).length,
      rejected: count('rejected'),
      skipped: count('skipped'),
      expired: count('expired'),
      failed: count('failed'),
    }
  })
  /**
   * What the last call needs said. The counts of a finished bulk call stand until every request has its outcome: a
   * delete counted as failed can still be `deleting` while the server recovers it.
   */
  const messages = computed<FileRequestText[]>(() => {
    const said = [problem.value, downloadProblem.value].flatMap((one) => (one ? [one.text] : []))
    if (problem.value) return said
    const counted = processing.value || phase.value === 'done' ? null : left.value ?? bulk.value
    return [...said, ...(['skipped', 'failed'] as const).flatMap((outcome) =>
      (counted?.[outcome] ? [{ key: `${texts}.bulk.result_${outcome}`, params: { n: counted[outcome] } }] : []))]
  })
  /** Changes with everything that changes the height or the words of the line. */
  const signature = computed(() => JSON.stringify([
    phase.value, processing.value, pending.value.length, running.value?.processed, counts.value,
    question.value?.place === 'line', messages.value,
  ]))

  function closeQuestion(): void {
    if (lockTimer !== null) clearTimeout(lockTimer)
    lockTimer = null
    questionLocked.value = false
    question.value = null
  }

  function ask(asked: FileRequestQuestion): void {
    closeQuestion()
    question.value = asked
    questionLocked.value = true
    lockTimer = setTimeout(() => { questionLocked.value = false }, QUESTION_LOCK_MS)
  }

  /** The window that asks is gone. */
  function leave(place: FileRequestPlace): void {
    if (question.value?.place === place) closeQuestion()
  }

  function settleBulk(): void {
    const shown = bulkOf(activity.value)?.id ?? null
    if (shown === sentOver) return
    if (shown !== null) sentBulk.value = null
    if (problem.value?.requestId === null) problem.value = null
  }

  const canDownload = (request: FileRequest): boolean => decidable.value && hasFile(kind, request)

  /** Hands the file of one request to the browser. It locks no decision. */
  async function download(request: FileRequest): Promise<void> {
    const service = chat.service()
    if (!service || !canDownload(request) || downloading.value.includes(request.id)) return
    downloading.value = [...downloading.value, request.id]
    downloadProblem.value = null
    try {
      const file = await service.download(request)
      saveBlob(file.blob, file.name)
    } catch (error) {
      downloadProblem.value = { text: { key: `${texts}.errors.${service.refusalOf(error).code}` }, requestId: request.id, unknown: false }
    } finally {
      downloading.value = downloading.value.filter((id) => id !== request.id)
    }
  }

  function trimSelection(): void {
    selected.value = pending.value.length < 2 ? [] : selectedPending.value.map((request) => request.id)
  }

  /** A newer server read of the same requests. */
  function follow(next: FileRequestActivity): void {
    if (next === activity.value) return
    const before = bulkOf(activity.value)?.id ?? null
    activity.value = next
    answered.value = new Map()
    trimSelection()
    if ((bulkOf(next)?.id ?? null) !== before) settleBulk()
    const waits = (id: string) => pending.value.some((request) => request.id === id)
    if (problem.value?.unknown && problem.value.requestId && !waits(problem.value.requestId)) problem.value = null
    const failed = downloadProblem.value?.requestId
    if (failed && !requests.value.some((request) => request.id === failed && canDownload(request))) downloadProblem.value = null
    if (question.value && (processing.value || !question.value.requests.some((request) => waits(request.id)))) closeQuestion()
  }

  function answer(decided: readonly FileRequest[]): void {
    answered.value = new Map([...answered.value, ...decided.map((request) => [request.id, request] as const)])
    trimSelection()
  }

  async function sendOne(service: FileRequestService, decision: FileRequestDecision, request: FileRequest, approval: FileRequestApproval | null): Promise<FileRequestTarget | null> {
    try {
      answer([await service.decide(request, decision, approval)])
    } catch (error) {
      const refusal = service.refusalOf(error)
      if (refusal.target) return refusal.target
      const unknown = refusal.code === 'network'
      problem.value = { text: { key: unknown ? `${texts}.bulk.unconfirmed` : `${texts}.errors.${refusal.code}` }, requestId: request.id, unknown }
    }
    return null
  }

  async function sendMany(service: FileRequestService, decision: FileRequestDecision, targets: readonly FileRequest[]): Promise<void> {
    sentOver = bulkOf(activity.value)?.id ?? null
    try {
      const reply = await service.decideMany(decision, targets)
      sentBulk.value = reply.bulk ?? null
      left.value = reply.left ?? null
      selected.value = []
      answer(reply.decided ?? [])
      // Carried out before it answered: the requests no longer wait, though no read shows it yet.
      if (reply.bulk && !reply.bulk.running) answer(targets.map((request) => ({ ...request, status: decision === 'accept' ? 'deleting' : 'rejected' })))
    } catch {
      // The call may have been carried out, also in part: never claim either way.
      problem.value = { text: { key: `${texts}.bulk.unconfirmed` }, requestId: null, unknown: true }
    }
    settleBulk()
  }

  async function send(decision: FileRequestDecision, targets: readonly FileRequest[], inBulk: boolean, approval: FileRequestApproval | null): Promise<void> {
    const service = chat.service()
    if (!service || processing.value) return
    closeQuestion()
    problem.value = null
    downloadProblem.value = null
    left.value = null
    sending.value = decision
    const moved = inBulk ? null : await sendOne(service, decision, targets[0]!, approval)
    if (inBulk) await sendMany(service, decision, targets)
    sending.value = null
    if (moved) {
      chat.openDetail(targets[0]!.id)
      ask({ place: 'detail', decision, bulk: false, requests: targets, target: moved })
    }
    void chat.reread()
  }

  /**
   * A decision button. `row` is one of the list's rows: deleting is asked in the detail window. An upload whose name is taken
   * is approved in the detail window, where the way is chosen.
   */
  function decide(from: FileRequestPlace | 'row', decision: FileRequestDecision, of: readonly FileRequest[], approval: FileRequestApproval | null = null): void {
    if (locked.value) return
    const inBulk = decidesInBulk(from, of)
    const targets = decision === 'reject' ? [...of] : of.filter((request) => (inBulk ? canAcceptInBulk : canAccept)(kind, request))
    if (!targets.length) return
    if (!inBulk && decision === 'accept' && from !== 'detail' && targets[0]!.conflict) {
      chat.openDetail(targets[0]!.id)
      return
    }
    const asks = kind === 'evidence' ? decision === 'accept' : decision === 'reject' && targets.length > 1
    if (!asks) {
      void send(decision, targets, inBulk, approval)
      return
    }
    if (from === 'row') chat.openDetail(targets[0]!.id)
    ask({ place: from === 'row' ? 'detail' : from, decision, bulk: inBulk, requests: targets, target: null })
  }

  function confirm(): void {
    const asked = question.value
    if (!asked || questionLocked.value) return
    void send(asked.decision, asked.requests, asked.bulk, asked.target && { expectedDocId: asked.target.docId, conflict: 'keep_both', existingSha256: null })
  }

  function select(id: string, on: boolean): void {
    if (locked.value) return
    const rest = selected.value.filter((value) => value !== id)
    selected.value = on ? [...rest, id] : rest
  }
  function selectAll(on: boolean): void {
    if (!locked.value) selected.value = on ? pending.value.map((request) => request.id) : []
  }

  return reactive({
    id: first.id, kind, texts, requests, pending, selected, selectedPending, scope, question, questionLocked, problem, running,
    processing, decidable, locked, phase, counts, messages, signature, downloading, downloadProblem,
    service: chat.service, canDownload, download, follow, decide, confirm, closeQuestion, leave, select, selectAll,
  })
}

export type FileRequestGroup = ReturnType<typeof createFileRequestGroup>
