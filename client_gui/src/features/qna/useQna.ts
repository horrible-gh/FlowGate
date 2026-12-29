// the Q&A tab's state and its tab number.
// The questions are those of the selected Node's document (`target.docId`): a task instruction Node
// shows the instruction's questions, its report Node the report's (D#1 §10.3). They are read through
// useInspectorResource and read again when the server registers a question or an answer on that
// document (`qna_q_registered` / `qna_answer_registered`, frames carrying the document's doc_id).
// Answering calls the existing v0.1 API, then reads its own resources again — success or refusal
// (D#1 §7.3, §8.1). Whether answering is possible also reads the Flow's AI activity and the group's
// disposal (`group_disposed` of the document read), the facts the server refuses on.
// (CH) — asking: the question line registers a person's question on the
// document (v0.1 POST /q/{doc_id}/questions, asker 'human'), then reads its own resources again.
// (CH) — registering and asking an AI are two steps: `ask` registers only;
// `requestAi` asks the chosen AI to answer one open question (v0.1 POST /q/{doc_id}/items/{id}/answers/
// ai-request with `provider_id`), then reads again. The AI run posts its answer on that question; it
// arrives with `qna_answer_registered` and shows under the question like any answer. Until it does the
// question is `awaiting` (the run the request started is still live); a refusal is kept per question.
// The AI choices are the project's providers (settingsChoicesRead — the same read the settings tab uses).
// (B5) — answering and asking an AI also need the body of the document to be checked
// (qnaBodyContext): the target card's line of the document (the Canvas read the slot rows show; its body state judged by
// cardLineWarns, the slot rows' rule), whether the questions are read as history, and `superseded_by` of the guard's
// document read. No other read is added. The guard's AI activity and its document are read apart: until the document
// read is back (or while its last read failed) the document is not confirmed current and nothing is answered, and a
// failed activity read does not drop a `superseded_by` the document read gave.
// one Q&A state per document at a time, shared by all its consumers: the Q&A tab and the ↗ windows the
// Frame draws apart from it (QnaWindowHost). The questions are read once for them, and what a window sends (an answer, an
// AI request) is the list's too — who is awaited, what was sent. The last consumer to leave a document ends its state.
// A card's Q&A (`useCardQna`, `useQnaCount`) covers every document of qnaCardDocuments: asking, the availability and the
// waiting marks stay those of the target's document, and the questions of the other documents are read beside it.
// A start card whose kind was changed also lists the questions left on its earlier documents (`predecessors` of the
// document read), as done ones: they are read there and never answered, so the tab number does not count them.
import { useAiProvidersChanged } from '@shared/aiProvidersChanged'
import {
  computed,
  effectScope,
  getCurrentInstance,
  reactive,
  ref,
  shallowReactive,
  shallowRef,
  watch,
  type ComputedRef,
  type EffectScope,
  type Ref,
  type ShallowRef,
} from 'vue'
import {
  cardLineWarns,
  documentContentRead,
  qaAnswer,
  qaAsk,
  qaErrorOf,
  qaRead,
  qaRequestAiAnswer,
  reviewActivityRead,
  reviewDocumentRead,
  settingsChoicesRead,
  type QaThread,
  type ReviewActivity,
  type SettingsChoices,
  type SettingsProvider,
} from '@/features/document'
import type { QnaTarget } from './qnaTarget'
import type { QnaFlowWritable } from './useQnaWindows'
import {
  captureInspectorResourceContext,
  inspectorEventMatches,
  useInspectorResource,
  type InspectorEventMatch,
  type InspectorResource,
  type InspectorResourceStatus,
} from '@/features/project/useInspectorResource'
import {
  qnaAiFailureKey,
  qnaAnswerReady,
  qnaAskFailureKey,
  qnaAskReady,
  qnaAvailability,
  qnaBodyContext,
  qnaCardDocuments,
  qnaCardItems,
  qnaCardSorted,
  qnaDone,
  qnaEarlierDocuments,
  qnaErrorKey,
  qnaFailureKey,
  qnaItemView,
  qnaTabCount,
  qnaView,
  type QnaAvailability,
  type QnaCardDocument,
  type QnaItemFacts,
  type QnaItemView,
} from './qnaModel'

/** Server events after which the questions are read again (D#1 §7.4). */
export const QNA_EVENTS = ['qna_q_registered', 'qna_answer_registered'] as const

/**
 * Run events of the Flow, after which the questions are read again too: a card started again, or its new result taking the
 * line of the one before, ends unanswered questions on any document of the Flow, and no Q&A event tells it. They reach a
 * window whose card is not the selected one, or that was opened from a notification.
 */
export const QNA_RUN_EVENTS = ['graph_run_status_changed', 'graph_node_state_changed'] as const

const THREAD_EVENTS: readonly string[] = [...QNA_EVENTS, ...QNA_RUN_EVENTS]

/** Server events after which the answering guard (AI activity, disposal) is read again. */
export const QNA_GUARD_EVENTS = ['ai_invoke_started', 'ai_invoke_finished', 'document_explorer_refresh'] as const

/** A guard event of any document of the target Flow, or of the target document itself. */
export const qnaGuardMatches: InspectorEventMatch = (frame, scope) => frame.groupId === scope.flowId || (scope.docId !== null && frame.docId === scope.docId)

/**
 * A Q&A event of any document of the target's card, a Flow-level one, or a run event of the Flow. The list and the tab
 * number are read apart, so each of them reads all of its documents again on the same events: neither keeps a question the
 * other no longer has.
 */
const qnaCardMatches = (target: () => QnaTarget | null): InspectorEventMatch => (frame, scope) =>
  inspectorEventMatches(frame, scope)
  || ((QNA_RUN_EVENTS as readonly string[]).includes(frame.type) && frame.groupId === scope.flowId)
  || qnaCardDocuments(target()).some((document) => document.docId === frame.docId)

/** The card's present attempt, or null. */
const attemptOf = (target: QnaTarget | null): string | null => target?.nodeRun?.attemptId ?? null

interface QnaActivityGuard {
  readonly aiRunning: boolean
}

interface QnaDocumentGuard {
  readonly groupDisposed: boolean
  /** a later document supersedes the target document. */
  readonly superseded: boolean
  /** The documents a kind change handed over to the target document, the nearest first. */
  readonly predecessors: readonly string[]
}

export interface QnaOptions {
  /** the questions are read as history — nothing is answered or asked of an AI. */
  readonly history?: () => boolean
  /**
   * The Designer's archive check (the Inspector tab's): an answer, a question or an AI request waits for the Flow's archive
   * answer, the lock shown being the last one while it is read again. Kept by the document's shared state for its windows.
   */
  readonly writable?: QnaFlowWritable
  /**
   * Whether this consumer needs the project's events now (default: always). The document's shared state hears them
   * while any of its consumers does; a consumer that does not reads again with `reload`.
   */
  readonly listen?: () => boolean
}

export interface QnaFailure {
  readonly itemId: number
  readonly key: string
}

export interface QnaAskFailure {
  readonly key: string
}

/** One read of the state, for a consumer that repeats it apart from the others. */
export interface QnaRead {
  readonly status: Readonly<Ref<InspectorResourceStatus>>
  /** What the last answered read threw, or null; it stays while the read is repeated. */
  readonly error: Readonly<Ref<unknown>>
  reload(): Promise<void>
}

export interface QnaReads {
  readonly questions: QnaRead
  /** The document: whether its group is disposed and whether a later document supersedes it. */
  readonly document: QnaRead
  /** The AI activity of the Flow. */
  readonly activity: QnaRead
}

export interface QnaState {
  readonly items: ComputedRef<readonly QnaItemView[] | null>
  readonly availability: ComputedRef<QnaAvailability>
  readonly status: Readonly<Ref<InspectorResourceStatus>>
  readonly stale: Readonly<Ref<boolean>>
  /** Message key of the failed read, or null. */
  readonly errorKey: ComputedRef<string | null>
  /** The question whose answer is waiting for the server or for the read after it, or null. */
  readonly busy: Readonly<Ref<number | null>>
  /** The last refused answer of this document, or null. */
  readonly failure: Readonly<Ref<QnaFailure | null>>
  /** An answer to the question could be sent as it is. */
  ready(itemId: number, body: string, picked: readonly string[]): boolean
  /** Answers one question (prose trimmed); nothing is sent when it is not ready or not enabled. */
  answer(itemId: number, body: string, picked: readonly string[]): Promise<boolean>
  /** A question is waiting for the server. */
  readonly asking: Readonly<Ref<boolean>>
  /** The last refused question of this document, or null. */
  readonly askFailure: Readonly<Ref<QnaAskFailure | null>>
  /** Registers a person's question (trimmed); true when it is stored. Nothing is sent when blank or not enabled. */
  ask(body: string): Promise<boolean>
  /** The question whose AI answer request is waiting for the server or for the read after it, or null. */
  readonly requesting: Readonly<Ref<number | null>>
  /** Questions an AI run was started for from here that have no answer yet. */
  readonly awaiting: ComputedRef<ReadonlySet<number>>
  /** The last refused AI answer request of this document, or null. */
  readonly aiFailure: Readonly<Ref<QnaFailure | null>>
  /** Asks the AI to answer one open question; true when the server started the run. */
  requestAi(itemId: number, providerId: string | null): Promise<boolean>
  /** The project's AIs an answer may be asked of, and the project's default. */
  readonly providers: ComputedRef<readonly SettingsProvider[]>
  readonly defaultProviderId: ComputedRef<string | null>
  readonly providersStatus: Readonly<Ref<InspectorResourceStatus>>
  reload(): Promise<void>
  /** The reads `reload` repeats together, each on its own. */
  readonly reads: QnaReads
  /** The documents a kind change handed over to this one, the nearest first; empty before the document is read. */
  readonly predecessors: ComputedRef<readonly string[]>
  /** An AI run owned the Flow when its activity was last read. */
  readonly aiRunning: ComputedRef<boolean>
  /**
   * Takes a read of the Flow's AI activity made for several documents, in the order of this document's own reads. When it
   * says that no run is active, the questions asked of an AI before it wait no longer.
   */
  followActivity(read: Promise<ReviewActivity>): Promise<void>
}

function createQna(target: () => QnaTarget | null, options: QnaOptions = {}, writable: () => QnaFlowWritable | null = () => options.writable ?? null): QnaState {
  const qnaWritable = (flowId: string) => writable()?.(flowId) ?? true
  const { listen } = options
  const thread = useInspectorResource<QaThread>({
    target,
    listen,
    read: qaRead,
    events: THREAD_EVENTS,
    matches: options.history?.() === true ? undefined : qnaCardMatches(target),
  })
  // A new attempt may also come with a Canvas read before its run event does.
  watch(
    () => [target()?.docId ?? null, attemptOf(target())],
    ([docId, attempt], [docBefore, attemptBefore]) => {
      if (docId === docBefore && attempt !== attemptBefore) void thread.reload()
    },
  )
  // A read made elsewhere that the next activity read takes instead of asking the server itself (followActivity).
  let followed: Promise<ReviewActivity> | null = null
  const activityGuard = useInspectorResource<QnaActivityGuard>({
    target,
    listen,
    read: async () => {
      const flowId = target()?.flowId
      if (!flowId) throw new Error('no target Flow')
      return { aiRunning: (await (followed ?? reviewActivityRead(flowId))).active }
    },
    events: QNA_GUARD_EVENTS,
    matches: qnaGuardMatches,
  })
  const documentGuard = useInspectorResource<QnaDocumentGuard>({
    target,
    listen,
    read: async (docId) => {
      const document = await reviewDocumentRead(docId)
      return {
        groupDisposed: document.groupDisposed,
        superseded: document.record.supersededBy !== null,
        predecessors: document.predecessorDocIds,
      }
    },
    events: QNA_GUARD_EVENTS,
    matches: qnaGuardMatches,
  })
  const reloadGuard = () => Promise.all([activityGuard.reload(), documentGuard.reload()])
  // The AI choices belong to the project (read once per project, like the settings tab's choices).
  const choices = useInspectorResource<SettingsChoices>({
    target: () => {
      const current = target()
      return current ? { projectId: current.projectId, flowId: current.flowId, docId: current.projectId } : null
    },
    read: settingsChoicesRead,
    events: [],
    listen,
  })
  useAiProvidersChanged(() => { void choices.reload() })

  const busy = ref<number | null>(null)
  const failure = ref<QnaFailure | null>(null)
  const asking = ref(false)
  const askFailure = ref<QnaAskFailure | null>(null)
  const requesting = ref<number | null>(null)
  const aiFailure = ref<QnaFailure | null>(null)
  // Questions of this document answered from here. The server adds an answer on every POST, so such a
  // question is not sent again even while the questions shown are still a read from before the answer
  // (the read after it superseded, failed or not back yet).
  const sent = reactive(new Set<number>())
  // Questions an AI run was started for from here; a question leaves when its answer arrives, and all of
  // them when the Flow's AI run is over (the run answers, or ends without an answer).
  const requested = reactive(new Set<number>())

  // A refusal and the questions answered belong to the document they were answered for.
  watch(
    () => target()?.docId ?? null,
    () => {
      failure.value = null
      askFailure.value = null
      aiFailure.value = null
      sent.clear()
      requested.clear()
    },
  )

  const readThread = computed(() => {
    const read = thread.data.value
    const current = target()
    return read && current && read.docId === current.docId ? read : null
  })

  const items = computed(() => (readThread.value ? qnaView(readThread.value.items, readThread.value.docId) : null))

  // superseded, or not (false), or not known (null) — the document read is not back, or its last
  // read failed. A superseded document once read stays so.
  const superseded = computed<boolean | null>(() => {
    const read = documentGuard.data.value
    if (read?.superseded === true) return true
    return read !== null && documentGuard.status.value !== 'error' ? false : null
  })

  // whether the body can be checked — the card line's state as the slot rows judge it.
  const bodyContext = computed(() => {
    const current = target()
    return qnaBodyContext({
      docId: current?.docId ?? null,
      lines: (current?.cardDocuments ?? []).map((line) => ({
        docId: line.docId,
        docType: line.docType,
        hasBody: line.hasBody,
        readable: line.bodyState === 'readable',
        unreadable: cardLineWarns(line),
      })),
      history: options.history?.() === true,
      superseded: superseded.value,
    })
  })

  const availability = computed(() =>
    qnaAvailability({
      readOnly: target()?.readOnly ?? null,
      // An unanswered guard read does not block here: the server refuses on the same facts (the document
      // read not back closes answering through the body context).
      groupDisposed: documentGuard.data.value?.groupDisposed === true,
      aiRunning: activityGuard.data.value?.aiRunning === true,
      busy: busy.value !== null,
      asking: asking.value,
      requesting: requesting.value !== null,
      body: bodyContext.value,
    }),
  )

  const errorKey = computed(() => (thread.status.value === 'error' ? qnaErrorKey(qaErrorOf(thread.error.value).kind) : null))

  const awaiting = computed<ReadonlySet<number>>(() => {
    const done = new Set((readThread.value?.items ?? []).filter(qnaDone).map((item) => item.id))
    return new Set([...requested].filter((id) => !done.has(id)))
  })

  // The run is over: whatever it answered is in the thread; nothing waits any more.
  watch(
    () => activityGuard.data.value?.aiRunning === true,
    (running, before) => {
      if (before && !running) requested.clear()
    },
  )

  async function followActivity(read: Promise<ReviewActivity>): Promise<void> {
    const waiting = [...requested]
    followed = read
    const taken = activityGuard.reload()
    followed = null
    await taken
    // A run that was over before any read saw it running leaves no change to act on (the watch above).
    if (activityGuard.status.value === 'ready' && activityGuard.data.value?.aiRunning === false) waiting.forEach((id) => requested.delete(id))
  }

  function ready(itemId: number, body: string, picked: readonly string[]): boolean {
    const item = readThread.value?.items.find((candidate) => candidate.id === itemId)
    return !!item && !sent.has(itemId) && qnaAnswerReady(item, body, picked)
  }

  async function answer(itemId: number, body: string, picked: readonly string[]): Promise<boolean> {
    const current = target()
    if (!current?.docId || !availability.value.answer.enabled || !ready(itemId, body, picked)) return false
    const docId = current.docId
    busy.value = itemId
    failure.value = null
    let ok = false
    try {
      const allowed = qnaWritable(current.flowId)
      if (allowed !== true && !(await allowed)) return false
      try {
        await qaAnswer({ docId, itemId, body: body.trim(), selectedOptionIds: picked })
        ok = true
        if (target()?.docId === docId) sent.add(itemId)
      } catch (error) {
        if (target()?.docId === docId) failure.value = { itemId, key: qnaFailureKey(qaErrorOf(error).kind) }
      }
      // Success or refusal, the questions and the guard are read again from the server; answering
      // stays closed until that read is back, so the old form cannot send the same answer twice.
      await Promise.all([thread.reload(), reloadGuard()])
    } finally {
      busy.value = null
    }
    return ok
  }

  async function ask(body: string): Promise<boolean> {
    const current = target()
    const question = body.trim()
    if (!current?.docId || !availability.value.ask.enabled || !qnaAskReady(question)) return false
    const docId = current.docId
    asking.value = true
    askFailure.value = null
    let stored = false
    try {
      const allowed = qnaWritable(current.flowId)
      if (allowed !== true && !(await allowed)) return false
      try {
        await qaAsk({ docId, body: question })
        stored = true
      } catch (error) {
        if (target()?.docId === docId) askFailure.value = { key: qnaAskFailureKey(qaErrorOf(error).kind) }
      }
      // Success or refusal, the questions and the guard are read again; asking stays closed until that
      // read is back.
      await Promise.all([thread.reload(), reloadGuard()])
    } finally {
      asking.value = false
    }
    return stored
  }

  async function requestAi(itemId: number, providerId: string | null): Promise<boolean> {
    const current = target()
    const item = readThread.value?.items.find((candidate) => candidate.id === itemId)
    if (!current?.docId || !availability.value.ai_request.enabled || !item || qnaDone(item)) return false
    const docId = current.docId
    requesting.value = itemId
    aiFailure.value = null
    let started = false
    try {
      const allowed = qnaWritable(current.flowId)
      if (allowed !== true && !(await allowed)) return false
      try {
        await qaRequestAiAnswer(docId, itemId, providerId)
        started = true
        if (target()?.docId === docId) requested.add(itemId)
      } catch (error) {
        if (target()?.docId === docId) aiFailure.value = { itemId, key: qnaAiFailureKey(qaErrorOf(error).kind) }
      }
      // Success or refusal, the questions and the guard (the AI run just started) are read again;
      // requesting stays closed until that read is back.
      await Promise.all([thread.reload(), reloadGuard()])
    } finally {
      requesting.value = null
    }
    return started
  }

  return {
    items,
    availability,
    status: thread.status,
    stale: thread.stale,
    errorKey,
    busy,
    failure,
    ready,
    answer,
    asking,
    askFailure,
    ask,
    requesting,
    awaiting,
    aiFailure,
    requestAi,
    providers: computed(() => choices.data.value?.providers ?? []),
    defaultProviderId: computed(() => choices.data.value?.defaultProviderId ?? null),
    providersStatus: choices.status,
    reload: async () => {
      await Promise.all([thread.reload(), reloadGuard()])
    },
    reads: { questions: thread, document: documentGuard, activity: activityGuard },
    predecessors: computed(() => documentGuard.data.value?.predecessors ?? []),
    aiRunning: computed(() => activityGuard.data.value?.aiRunning === true),
    followActivity,
  }
}

interface SharedQna {
  state: QnaState
  /** The latest target of the document given by any of its consumers. */
  readonly target: ShallowRef<QnaTarget | null>
  readonly scope: EffectScope
  users: number
  /** Whether each of its consumers needs the project's events now. */
  readonly listeners: Set<() => boolean>
  /** The archive check the latest consumer gave (the Inspector tab's), or null. */
  writable: QnaFlowWritable | null
}

// Per app (a test mounts each case in an app of its own); an entry ends with its last consumer.
const sharedQna = new WeakMap<object, Map<string, SharedQna>>()
const appless = {}
let unshared = 0

/**
 * The Q&A state of the target's document (see createQna), shared with every other consumer of the same document and
 * mode (live / history) in this app. A target without a document has a state of its own. It must run in a component
 * setup or an effect scope; leaving it leaves the document.
 */
export function useQna(target: () => QnaTarget | null, options: QnaOptions = {}): QnaState {
  const app = getCurrentInstance()?.appContext ?? appless
  const inResourceContext = captureInspectorResourceContext()
  let entries = sharedQna.get(app)
  if (!entries) {
    entries = new Map()
    sharedQna.set(app, entries)
  }
  const shared = entries
  const own = `own:${++unshared}`
  const listen = () => options.listen?.() ?? true
  const keyOf = () => {
    const current = target()
    if (!current?.docId) return own
    return [options.history?.() === true ? 'history' : 'live', current.projectId, current.flowId, current.docId].join('\n')
  }
  const current = shallowRef<SharedQna | null>(null)
  watch(
    keyOf,
    (key, _before, onCleanup) => {
      let entry = shared.get(key)
      if (!entry) {
        const selected = shallowRef(target())
        const scope = effectScope(true)
        const listeners = shallowReactive(new Set([listen]))
        const created: SharedQna = { state: null as unknown as QnaState, target: selected, scope, users: 0, listeners, writable: options.writable ?? null }
        const sharedOptions = { ...options, listen: () => [...listeners].some((wanted) => wanted()) }
        created.state = inResourceContext(() => scope.run(() => createQna(() => selected.value, sharedOptions, () => created.writable))!)
        entry = created
        shared.set(key, entry)
      }
      const mine = entry
      mine.users++
      mine.listeners.add(listen)
      if (options.writable) mine.writable = options.writable
      mine.target.value = target()
      current.value = mine
      onCleanup(() => {
        mine.listeners.delete(listen)
        if (--mine.users > 0) return
        mine.scope.stop()
        if (shared.get(key) === mine) shared.delete(key)
      })
    },
    { immediate: true, flush: 'sync' },
  )
  // The same document given again (its read-only verdict, its card lines): the shared state follows it.
  watch(target, (value) => {
    if (current.value) current.value.target.value = value
  }, { flush: 'sync' })

  const state = () => current.value!.state
  const follow = <T>(read: (from: QnaState) => Readonly<Ref<T>>): ComputedRef<T> => computed(() => read(state()).value)
  const followRead = (name: keyof QnaReads): QnaRead => ({
    status: follow((from) => from.reads[name].status),
    error: follow((from) => from.reads[name].error),
    reload: () => state().reads[name].reload(),
  })
  return {
    items: follow((from) => from.items),
    availability: follow((from) => from.availability),
    status: follow((from) => from.status),
    stale: follow((from) => from.stale),
    errorKey: follow((from) => from.errorKey),
    busy: follow((from) => from.busy),
    failure: follow((from) => from.failure),
    ready: (itemId, body, picked) => state().ready(itemId, body, picked),
    answer: (itemId, body, picked) => state().answer(itemId, body, picked),
    asking: follow((from) => from.asking),
    askFailure: follow((from) => from.askFailure),
    ask: (body) => state().ask(body),
    requesting: follow((from) => from.requesting),
    awaiting: follow((from) => from.awaiting),
    aiFailure: follow((from) => from.aiFailure),
    requestAi: (itemId, providerId) => state().requestAi(itemId, providerId),
    providers: follow((from) => from.providers),
    defaultProviderId: follow((from) => from.defaultProviderId),
    providersStatus: follow((from) => from.providersStatus),
    reload: () => state().reload(),
    reads: { questions: followRead('questions'), document: followRead('document'), activity: followRead('activity') },
    predecessors: follow((from) => from.predecessors),
    aiRunning: follow((from) => from.aiRunning),
    followActivity: (read) => state().followActivity(read),
  }
}

interface QnaThreads {
  /** The questions of each document read; a document whose read failed keeps its last ones, or is absent. */
  readonly threads: ReadonlyMap<string, readonly QnaItemFacts[]>
  /** What a failed read threw, or null. */
  readonly error: unknown
}

/**
 * The questions of several documents of the target's card, read together and again on the Q&A events of the card, on the
 * run events of its Flow and when the card gets a new attempt.
 * The key names the target's document first, so a document or an attempt joining or leaving the card keeps what is shown.
 */
function useQnaThreads(target: () => QnaTarget | null, docIds: () => readonly string[], listen?: () => boolean): InspectorResource<QnaThreads> {
  const resource: InspectorResource<QnaThreads> = useInspectorResource<QnaThreads>({
    target: () => {
      const current = target()
      const ids = docIds()
      return current && ids.length ? { projectId: current.projectId, flowId: current.flowId, docId: [current.docId ?? '', attemptOf(current) ?? '', ...ids].join('\n') } : null
    },
    read: async (key) => {
      const ids = key.split('\n').slice(2)
      const reads = await Promise.allSettled(ids.map((id) => qaRead(id)))
      const before = resource.data.value?.threads
      const threads = new Map<string, readonly QnaItemFacts[]>()
      let error: unknown = null
      reads.forEach((read, index) => {
        const id = ids[index]!
        if (read.status === 'fulfilled') {
          threads.set(id, read.value.items)
          return
        }
        error ??= read.reason
        const kept = before?.get(id)
        if (kept) threads.set(id, kept)
      })
      return { threads, error }
    },
    events: THREAD_EVENTS,
    listen,
    matches: qnaCardMatches(target),
    identity: (key) => key.split('\n', 1)[0] ?? '',
  })
  return resource
}

export interface CardQnaState extends QnaState {
  /** The documents the list covers, in the card's order; empty for history. */
  readonly documents: ComputedRef<readonly QnaCardDocument[]>
  /** The target a question's window is opened for: the card's target on the question's own document. */
  windowTarget(docId: string): Promise<QnaTarget | null>
}

/**
 * The Q&A of a card: the state of the target's document (useQna) with the questions of the card's other documents and
 * of the documents its AI asked on in the same list. The list waits for the first read of all of them; a document that
 * could not be read leaves its error beside the others' questions. The questions of the earlier documents of a start
 * card join the list once they are read, as done ones. History is the one document only.
 */
export function useCardQna(target: () => QnaTarget | null, options: QnaOptions = {}): CardQnaState {
  const own = useQna(target, options)
  const present = computed(() => (options.history?.() === true ? [] : qnaCardDocuments(target())))
  const earlier = computed(() => (options.history?.() === true ? [] : qnaEarlierDocuments(own.predecessors.value, present.value)))
  const documents = computed(() => [...present.value, ...earlier.value])
  const others = computed(() => present.value.filter((document) => document.docId !== target()?.docId))
  const threads = useQnaThreads(target, () => others.value.map((document) => document.docId), options.listen)
  const earlierThreads = useQnaThreads(target, () => earlier.value.map((document) => document.docId), options.listen)
  const waiting = computed(() => others.value.length > 0 && threads.data.value === null)

  const errorKey = computed(() => {
    if (own.errorKey.value !== null) return own.errorKey.value
    const error = threads.data.value?.error ?? earlierThreads.data.value?.error ?? null
    return error === null ? null : qnaErrorKey(qaErrorOf(error).kind)
  })

  const items = computed<readonly QnaItemView[] | null>(() => {
    if (!others.value.length && !earlier.value.length) return own.items.value
    if (waiting.value || (own.items.value === null && own.errorKey.value === null)) return null
    const read = threads.data.value?.threads
    const rest = others.value.flatMap((document) =>
      qnaCardItems(document, read?.get(document.docId) ?? []).map((item) => qnaItemView(item, document.docId)),
    )
    const before = earlierThreads.data.value?.threads
    const left = earlier.value.flatMap((document) =>
      (before?.get(document.docId) ?? []).map((item) => qnaItemView({ ...item, ended: true }, document.docId)),
    )
    return qnaCardSorted([...(own.items.value ?? []), ...rest, ...left], documents.value)
  })

  async function windowTarget(docId: string): Promise<QnaTarget | null> {
    const current = target()
    if (!current || docId === current.docId) return current
    if (current.cardDocuments.some((line) => line.docId === docId)) return { ...current, docId }
    // A document of another card has no line here: its body is read, as answering needs one that can be checked.
    const docType = documents.value.find((document) => document.docId === docId)?.docType ?? null
    const body = await documentContentRead(docId).catch(() => null)
    const stored = body !== null && !body.missing
    const hasBody = stored && body.content.trim() !== ''
    return { ...current, docId, docType, cardDocuments: [{ docId, docType, hasBody, bodyState: stored ? 'readable' : body?.reason ?? null }] }
  }

  return {
    ...own,
    documents,
    items,
    errorKey,
    status: computed(() => (waiting.value ? 'loading' : own.status.value)),
    windowTarget,
    reload: async () => {
      await Promise.all([own.reload(), threads.reload(), earlierThreads.reload()])
    },
  }
}

/**
 * The Q&A tab number supplier: the questions that still need an answer in the card's list (useCardQna), read
 * on its own and again on the Q&A events. None while there is no target document, before the first read succeeds, or
 * when every question is answered; a failed read again keeps the last known number.
 */
export function useQnaCount(target: Readonly<Ref<QnaTarget | null>>): Readonly<Ref<number | null>> {
  const documents = computed(() => qnaCardDocuments(target.value))
  const resource = useQnaThreads(() => target.value, () => documents.value.map((document) => document.docId))
  return computed(() => {
    const read = resource.data.value?.threads
    return read ? qnaTabCount(documents.value.flatMap((document) => [...qnaCardItems(document, read.get(document.docId) ?? [])])) : null
  })
}
