// S3 — the editor of one Flow's Graph draft: applies edit commands, keeps
// their undo, and stores the whole draft (P0008 S3-1, whole replacement) after a quiet time.
//
// - One save of the draft on the wire at a time; edits made meanwhile go out in the next save,
//   which carries the version the previous one answered (P0008 `draft_version`).
// - A save answering keys for `tmp_` nodes / edges renames them everywhere (model, undo) and
//   reports the renames (`onKeys`), so the Center can move the selection and store positions.
// - `draft_version_conflict` (another tab / user saved first, P0008 S3-2) stops saving: the
//   status becomes `conflict` and edits are kept on screen until the Graph is read again.
// - `dispose` (tab closed) sends what waits; edits made while a save ran still go out right after
//   it, and that save's `onKeys` still reports the renames (the owner stores the new positions).
// - every stored save is reported (`onSaved`) with what the server answered,
//   so the Center can show the card lines the save made without reading the Flow again.
// - an undone entry waits in a redo stack (same renames as the undo stack);
//   a new edit empties it, a fresh read of the Flow empties both (unless the draft is as our own edits left it:
//   `keepHistory`). The stacks may come from an earlier editor of the same Canvas (`history`).
// - card moves go on the same stacks (editHistory.ts
//   `move` entries, `record`); stepping one hands its positions to `onMove` (the Center's move path and
//   layout save) and saves no draft. `place` keeps the draft's own positions where the cards are, so a
//   removed card comes back where it was. An editor without `save` edits nothing: it keeps the move
//   history of a Flow whose Graph is no editable draft.
// Pure TypeScript, no Vue: the Center session mirrors `status` into its reactive state.
import { readPending, writePending, rebaseDraft, type PendingDraft } from './pendingDraft'
import type { FlowDraftError, FlowDraftSaveResult } from '../graph/flowGraphSource'
import { CLIENT_KEY_PREFIX, draftContent, remapDraft, type DraftModel } from './draftModel'
import { createHistoryStacks, editEntry, moveEntry, movePlacements, remapEntry, renameEntry, type HistoryStack, type HistoryStacks, type NodeMove, type NodePlacement } from './editHistory'
import { applyCommand, applyCommandsWithUndo, reviveCommands, type EditCommand } from './graphEditCommands'
import type { SubflowStep } from './subflowSteps'

/**
 * the placement rules' refusals of a save (a card attached after a card whose next card started, an arrow
 * feeding a plain card from two lines, a new arrow at a discarded card). Sending the same draft again is refused the same way, so the editor keeps the edit
 * on screen without retrying it; the next edit (an undo included) is saved as usual. The Canvas tells the server's words.
 */
export const PLACEMENT_REFUSALS: ReadonlySet<string> = new Set(['graph_anchor_closed', 'graph_join_card_required', 'graph_discarded_card_link'])

export const DRAFT_SAVE_DELAY_MS = 400
const UNDO_LIMIT = 100

/** `idle` saved, `pending` waiting to send, `saving` on the wire, `error` / `conflict` refused. */
export type DraftEditStatus = 'idle' | 'pending' | 'saving' | 'error' | 'conflict'

export interface DraftEditorOptions {
  storageKey?: string
  /** The undo / redo this Canvas had when it was left (absent: none). */
  history?: HistoryStacks
  recover?(): Promise<{ model: DraftModel; version: number }>
  onRecovered?(): void
  /** Absent: a moves-only history (no structure edit applies). */
  save?(version: number, content: ReturnType<typeof draftContent>): Promise<FlowDraftSaveResult>
  /** The draft (and undo) after a save renamed `tmp_` keys. */
  onKeys(keyMap: Readonly<Record<string, string>>): void
  /** a save was stored (after `onKeys`); its answer carries the card lines. */
  onSaved?(result: FlowDraftSaveResult): void
  /** Whether the card is discarded now: a removed one stays discarded when an undo brings it back under a new key. */
  discarded?(key: string): boolean
  /** Status / model / undo availability changed. */
  onChange(): void
  /** puts the cards of a stepped move entry there; whether any card went. */
  onMove?(placements: NodePlacement[]): boolean
  /** a stepped edit of two Canvases, taken off its stack: the owner asks the server and keeps the opposite entry. */
  onSubflow?(step: SubflowStep, from: HistoryStack): boolean
  delayMs?: number
}

export interface DraftEditor {
  model(): DraftModel
  version(): number
  status(): DraftEditStatus
  /** The refusal code of a failed save (`error` / `conflict`), else null. */
  errorCode(): string | null
  /** the server's words for that refusal (safe to show), else null. */
  errorMessage?(): string | null
  /** the refusal itself as the save rejected with it (its code, status, params), else null. */
  errorCause?(): unknown
  canUndo(): boolean
  canRedo(): boolean
  /** True while an edit is waiting or a save runs — a Graph read now could be older. */
  busy(): boolean
  /** `undoable: false` — the edit is saved but never offered to undo (a Flow's default node). */
  apply(command: EditCommand, undoable?: boolean): boolean
  /** several commands as one edit (one undo entry); false when any does not apply. */
  applyAll(commands: readonly EditCommand[]): boolean
  undo(): boolean
  redo(): boolean
  /** cards moved by one action — one undo entry (redo dropped). Whether it was kept. */
  record(moves: readonly NodeMove[]): boolean
  /** an edit of two Canvases the server made: new (redo dropped), or the opposite of a stepped one. */
  recordSubflow(step: SubflowStep, onto: 'new' | HistoryStack): void
  /** Cards and arrows that came back under new keys: the whole history follows. */
  renameKeys(renamed: Readonly<Record<string, string>>): void
  /** the draft's nodes take these positions (no save, no history). */
  place(placements: readonly NodePlacement[]): void
  /** Sends a waiting save now. */
  flush(): void
  /**
   * Resolves when nothing waits or runs: true when the draft is saved, false when refused. a draft refused
   * before is sent again first and the answer of that save decides (no early false for the earlier refusal).
   */
  settled(): Promise<boolean>
  /** The undo / redo of the Canvas; it goes on following the keys a save still on the wire answers. */
  history(): HistoryStacks
  /** A fresh read of the Flow: the draft as stored, its version, and no undo / redo (`keepHistory`: only we changed it). */
  reset(model: DraftModel, version: number, keepHistory?: boolean): void
  newKey(): string
  dispose(): void
}

let keySeq = 0

export function newClientKey(): string {
  if (globalThis.crypto?.getRandomValues) {
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16))
    return CLIENT_KEY_PREFIX + [...bytes].map(value => value.toString(16).padStart(2, '0')).join('')
  }
  keySeq += 1
  return `${CLIENT_KEY_PREFIX}${Date.now().toString(36)}${keySeq.toString(36)}`
}

/** The key a command adds (a node / an edge), else null. */
const addedKey = (command: EditCommand) =>
  command.type === 'add_node' ? command.node.key : command.type === 'connect' ? command.edge.key : null

const storedKeys = (model: DraftModel) =>
  new Set([...model.nodes, ...model.edges].filter((x) => !x.isNew).map((x) => x.key))

export function createDraftEditor(model: DraftModel, version: number, options: DraftEditorOptions): DraftEditor {
  const delay = options.delayMs ?? DRAFT_SAVE_DELAY_MS
  let current = model
  let base = model
  let saved = version
  const restored = readPending<PendingDraft>(options.storageKey)
  if (restored?.model?.nodes && restored.model.edges && restored.base?.nodes && restored.base.edges) {
    current = rebaseDraft(restored.base, restored.model, model).model
  }
  let failures = 0
  let status: DraftEditStatus = 'idle'
  let errorCode: string | null = null
  let errorMessage: string | null = null
  let errorCause: unknown = null
  const history = options.history ?? createHistoryStacks(UNDO_LIMIT)
  let timer: ReturnType<typeof setTimeout> | null = null
  let editSeq = current === model ? 0 : 1
  let sentSeq = 0
  let inFlight = false
  let disposed = false
  let savedKeys = storedKeys(model)
  let sentModel: DraftModel | null = null
  let waiters: Array<(ok: boolean) => void> = []

  const busy = () => inFlight || (!disposed && (timer !== null || editSeq !== sentSeq))
  function persist() {
    writePending(options.storageKey, editSeq !== sentSeq ? { model: current, base, version: saved } : null)
  }

  function settle(ok: boolean) {
    const list = waiters
    waiters = []
    for (const resolve of list) resolve(ok)
  }

  function setStatus(next: DraftEditStatus) {
    status = next
    persist()
    options.onChange()
  }

  function schedule() {
    if (disposed) return
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      send()
    }, failures ? Math.min(30000, 1000 * 2 ** Math.min(failures - 1, 5)) : delay)
    setStatus(inFlight ? 'saving' : errorCode !== null && errorCode !== 'draft_version_conflict' ? 'error' : 'pending')
  }

  function send() {
    const save = options.save
    if (!save || inFlight || editSeq === sentSeq) return
    inFlight = true
    const seq = editSeq
    const sent = current
    sentModel = sent
    setStatus('saving')
    let request: Promise<FlowDraftSaveResult>
    try {
      request = save(saved, draftContent(sent))
    } catch (error) {
      request = Promise.reject(error)
    }
    request.then(
      (result) => {
        inFlight = false
        sentSeq = seq
        saved = result.version
        base = remapDraft(sent, result.keyMap)
        failures = 0
        errorCode = null
        if (Object.keys(result.keyMap).length) {
          current = remapDraft(current, result.keyMap)
          history.map((entry) => remapEntry(entry, result.keyMap))
          options.onKeys(result.keyMap)
        }
        options.onSaved?.(result)
        // What the server holds now is what this save sent, not the (maybe newer) editor model.
        savedKeys = storedKeys(remapDraft(sent, result.keyMap))
        sentModel = null
        if (editSeq !== sentSeq) {
          send()
          return
        }
        setStatus('idle')
        if (timer === null) settle(true)
      },
      (error: FlowDraftError) => {
        inFlight = false
        sentModel = null
        errorCode = (error && typeof error.code === 'string' && error.code) || 'save_failed'
        errorMessage = (error && typeof error.message === 'string' && error.message) || null
        errorCause = error ?? null
        failures += 1
        setStatus(errorCode === 'draft_version_conflict' ? 'conflict' : 'error')
        settle(false)
        if (disposed) return
        if (errorCode === 'draft_version_conflict' && options.recover) {
          inFlight = true
          options.recover().then(latest => {
            const rebased = rebaseDraft(base, current, latest.model)
            current = rebased.model
            base = latest.model
            saved = latest.version
            if (Object.keys(rebased.keys).length) options.onKeys(rebased.keys)
            options.onRecovered?.()
          }).catch(() => {}).finally(() => { inFlight = false; schedule() })
        } else if (errorCode !== 'draft_version_conflict' && !PLACEMENT_REFUSALS.has(errorCode ?? '')) schedule()
      },
    )
  }

  function flush() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    send()
  }

  /** A card an entry adds back remembers the stored key it is discarded under now, or that it is not discarded. */
  function keepDiscard(command: EditCommand): EditCommand {
    if (command.type !== 'add_node' || !options.discarded) return command
    const { discardedFrom, ...node } = command.node
    if (!options.discarded(node.key)) return { ...command, node }
    return { ...command, node: { ...node, discardedFrom: (node.isNew && discardedFrom) || node.key } }
  }

  /** `made: 'new'` an edit of the user (redo is dropped), 'undo' / 'redo' a step through the history. */
  function edit(next: DraftModel, made: 'new' | 'undo' | 'redo', entry: EditCommand[] | null = null) {
    current = next
    const item = entry ? editEntry(entry.map(keepDiscard)) : null
    if (made === 'new') history.push(item)
    else if (item) history.keep(made === 'undo' ? 'redo' : 'undo', item)
    editSeq += 1
    if (status === 'error') { errorCode = null; failures = 0 }
    schedule()
  }

  /**
   * Takes the last entry of a stack and applies it. A saved node / edge the entry re-adds has no
   * stored key any more and comes back under a new one; the rest of the history follows the rename.
   * A move entry puts its cards back / forward (`onMove`); one whose cards are all gone is dropped.
   */
  function step(from: 'undo' | 'redo'): boolean {
    const original = history.top(from)
    if (status === 'conflict' || !original) return false
    history.take(from)
    if (original.kind === 'move') {
      const placed = options.onMove?.(movePlacements(original.moves, from)) === true
      if (placed) history.keep(from === 'undo' ? 'redo' : 'undo', original)
      options.onChange()
      return placed
    }
    if (original.kind === 'subflow') {
      const taken = options.onSubflow?.(original, from) === true
      options.onChange()
      return taken
    }
    // A save on the wire deletes every stored key its model lacks: those keys are gone for a revive.
    const serverKeys = sentModel ? new Set([...savedKeys].filter((k) => storedKeys(sentModel as DraftModel).has(k))) : savedKeys
    const entry = reviveCommands(original.commands, serverKeys, newClientKey)
    const applied = applyCommandsWithUndo(current, entry)
    if (!applied) {
      options.onChange()
      return false
    }
    const renamed: Record<string, string> = {}
    original.commands.forEach((command, i) => {
      const was = addedKey(command)
      const now = addedKey(entry[i])
      if (was !== null && now !== null && was !== now) renamed[was] = now
    })
    if (Object.keys(renamed).length) history.map((e) => renameEntry(e, renamed))
    edit(applied.model, from, applied.undo)
    return true
  }

  if (editSeq !== sentSeq) {
    status = 'pending'
    timer = setTimeout(() => { timer = null; send() }, delay)
  }

  return {
    model: () => current,
    version: () => saved,
    status: () => status,
    errorCode: () => errorCode,
    errorMessage: () => (errorCode === null ? null : errorMessage),
    errorCause: () => (errorCode === null ? null : errorCause),
    canUndo: () => history.size('undo') > 0 && status !== 'conflict',
    canRedo: () => history.size('redo') > 0 && status !== 'conflict',
    busy,
    apply(command, undoable = true) {
      if (status === 'conflict' || !options.save) return false
      const applied = applyCommand(current, command)
      if (!applied) return false
      edit(applied.model, 'new', undoable ? [...applied.undo] : null)
      return true
    },
    applyAll(commands) {
      if (status === 'conflict' || !options.save || !commands.length) return false
      const applied = applyCommandsWithUndo(current, commands)
      if (!applied) return false
      edit(applied.model, 'new', applied.undo)
      return true
    },
    undo: () => step('undo'),
    redo: () => step('redo'),
    record(moves) {
      if (status === 'conflict' || !moves.length) return false
      history.push(moveEntry([...moves]))
      options.onChange()
      return true
    },
    recordSubflow(entry, onto) {
      if (onto === 'new') history.push(entry)
      else history.keep(onto, entry)
      options.onChange()
    },
    renameKeys: (renamed) => history.map((entry) => renameEntry(entry, renamed)),
    history: () => history,
    place(placements) {
      const at = new Map(placements.map((p) => [p.nodeId, p] as const))
      if (!current.nodes.some((n) => at.has(n.key))) return
      current = { ...current, nodes: current.nodes.map((n) => (at.has(n.key) ? { ...n, x: at.get(n.key)!.x, y: at.get(n.key)!.y } : n)) }
      persist()
    },
    flush,
    settled() {
      // a refused draft (`error` / `conflict`) still waits to be sent (`busy`): it is sent again here and the
      // answer of that save resolves the wait, so a retry the server now stores counts as saved and not as the old refusal.
      if (!busy()) return Promise.resolve(status === 'idle')
      return new Promise((resolve) => {
        waiters.push(resolve)
        flush()
      })
    },
    reset(model, version, keepHistory = false) {
      if (timer) clearTimeout(timer)
      timer = null
      current = model
      base = model
      saved = version
      if (!keepHistory) history.clear()
      editSeq = sentSeq
      errorCode = null
      savedKeys = storedKeys(model)
      sentModel = null
      setStatus('idle')
      settle(true)
    },
    newKey: newClientKey,
    dispose() {
      disposed = true
      if (timer) {
        clearTimeout(timer)
        timer = null
        send()
      }
      settle(status === 'idle')
    },
  }
}
