// the card memos of the selected card and their writes. The list is read
// when a stored card is the target (a `tmp_` card and a Node without a definition have none). No server event
// announces a memo change, so every write follows its own answer at once and reads the list again.
// A write keeps the card it was made for: a window may outlive the selection of its card.
// the memo windows belong to the header [메모] (useCardMemoWindows), the list to the
// documents tab: a write from either is announced (`lastWrite`) and every list of that card follows it.
import { computed, getCurrentInstance, inject, ref, shallowRef, watch, type ComputedRef, type Ref } from 'vue'
import {
  cardMemoCreate,
  cardMemoDelete,
  cardMemoErrorOf,
  cardMemoList,
  cardMemoUpdate,
  type CardMemo,
  type CardMemoInput,
} from '@/features/document'
import { INSPECTOR_HOST } from '../../inspectorHost'
import { inspectorCardNodeKey, type InspectorTarget } from '../../inspectorTarget'
import { useDocumentRefusals } from '../../openDocument'
import { cardMemoFailure, cardMemoLockedReason, type CardMemoFailure } from './cardMemoModel'

/** A stored card: its Flow and node key. */
export interface CardMemoCard {
  readonly flowId: string
  readonly nodeKey: string
}

export type CardMemoWrite<T> = { readonly ok: true; readonly value: T } | { readonly ok: false; readonly failure: CardMemoFailure }

export interface CardMemoState {
  /** The selected stored card, or null (no memos). */
  readonly card: ComputedRef<CardMemoCard | null>
  /** The card's memos in written order. */
  readonly memos: Readonly<Ref<readonly CardMemo[]>>
  readonly status: Readonly<Ref<'idle' | 'loading' | 'ready' | 'error'>>
  /** The read failure (shown with a retry), or null. */
  readonly readFailure: Readonly<Ref<CardMemoFailure | null>>
  /** Why the memos cannot be changed here (a message key), or null. */
  readonly lockedReason: ComputedRef<string | null>
  reload(): Promise<void>
  create(card: CardMemoCard, input: CardMemoInput): Promise<CardMemoWrite<CardMemo>>
  update(card: CardMemoCard, memoId: string, input: CardMemoInput): Promise<CardMemoWrite<CardMemo>>
  remove(card: CardMemoCard, memoId: string): Promise<CardMemoWrite<string>>
}

export const sameCard = (a: CardMemoCard | null, b: CardMemoCard | null) => !!a && !!b && a.flowId === b.flowId && a.nodeKey === b.nodeKey

/** The stored card of a target, or null (a `tmp_` card, a Node without a definition). */
export function cardMemoCardOf(target: InspectorTarget | null): CardMemoCard | null {
  const nodeKey = inspectorCardNodeKey(target)
  return target && nodeKey ? { flowId: target.flowId, nodeKey } : null
}

interface CardMemoWritten {
  readonly card: CardMemoCard
  readonly change: (list: readonly CardMemo[]) => readonly CardMemo[]
}

/** The last answered write, from any window or list: every list of its card shows it and reads again. */
const lastWrite = shallowRef<CardMemoWritten | null>(null)

/** A refused call, as shown. A refusal that asks the list to be read again is announced as a write without change. */
function refused(card: CardMemoCard, error: unknown): CardMemoWrite<never> {
  const failure = cardMemoFailure(cardMemoErrorOf(error))
  if (failure.reread) lastWrite.value = { card, change: (list) => list }
  return { ok: false, failure }
}

/** Whether a write to the card's Flow may go now (the host's archive check); absent = it goes. */
export type CardMemoWritable = ((flowId: string) => boolean | Promise<boolean>) | undefined

const ARCHIVED: CardMemoWrite<never> = { ok: false, failure: { field: null, key: 'archived', message: '', reread: false } }

/** The Inspector host's archive check, inside a component (none outside one). */
export function cardMemoWritable(): CardMemoWritable {
  return (getCurrentInstance() ? inject(INSPECTOR_HOST, null) : null)?.flowWritable
}

export async function cardMemoWriteCreate(card: CardMemoCard, input: CardMemoInput, writable?: CardMemoWritable): Promise<CardMemoWrite<CardMemo>> {
  if (writable && !(await writable(card.flowId))) return ARCHIVED
  try {
    const memo = await cardMemoCreate(card.flowId, card.nodeKey, input)
    lastWrite.value = { card, change: (list) => [...list.filter((item) => item.memoId !== memo.memoId), memo] }
    return { ok: true, value: memo }
  } catch (error) {
    return refused(card, error)
  }
}

export async function cardMemoWriteUpdate(card: CardMemoCard, memoId: string, input: CardMemoInput, writable?: CardMemoWritable): Promise<CardMemoWrite<CardMemo>> {
  if (writable && !(await writable(card.flowId))) return ARCHIVED
  try {
    const memo = await cardMemoUpdate(card.flowId, card.nodeKey, memoId, input)
    lastWrite.value = { card, change: (list) => list.map((item) => (item.memoId === memo.memoId ? memo : item)) }
    return { ok: true, value: memo }
  } catch (error) {
    return refused(card, error)
  }
}

export async function cardMemoWriteRemove(card: CardMemoCard, memoId: string, writable?: CardMemoWritable): Promise<CardMemoWrite<string>> {
  if (writable && !(await writable(card.flowId))) return ARCHIVED
  try {
    await cardMemoDelete(card.flowId, card.nodeKey, memoId)
    lastWrite.value = { card, change: (list) => list.filter((item) => item.memoId !== memoId) }
    return { ok: true, value: memoId }
  } catch (error) {
    return refused(card, error)
  }
}

export function useCardMemo(target: () => InspectorTarget | null): CardMemoState {
  const card = computed<CardMemoCard | null>(() => cardMemoCardOf(target()))
  const memos = shallowRef<readonly CardMemo[]>([])
  const status = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
  const readFailure = shallowRef<CardMemoFailure | null>(null)
  // A memo follows the document permissions (the server's rule): the Inspector's refusal of `project.document.update`
  // locks the memos' change and delete like a conflict view does (the reason text is the server's sentence, see the section).
  const refusals = useDocumentRefusals()
  const lockedReason = computed(() => cardMemoLockedReason(target()) ?? (refusals.update.value !== null ? 'locked.permission' : null))
  const writable = cardMemoWritable()
  // Request order: only the latest read may set the list.
  let generation = 0

  async function reload(): Promise<void> {
    const current = card.value
    const seq = ++generation
    if (!current) {
      memos.value = []
      status.value = 'idle'
      readFailure.value = null
      return
    }
    if (status.value !== 'ready') status.value = 'loading'
    try {
      const read = await cardMemoList(current.flowId, current.nodeKey)
      if (seq !== generation) return
      memos.value = read
      status.value = 'ready'
      readFailure.value = null
    } catch (error) {
      if (seq !== generation) return
      readFailure.value = cardMemoFailure(cardMemoErrorOf(error))
      // A failed read again keeps the shown list; the first one shows the reason.
      if (status.value !== 'ready') status.value = 'error'
    }
  }

  watch(
    () => (card.value ? `${card.value.flowId}\n${card.value.nodeKey}` : ''),
    () => {
      memos.value = []
      status.value = 'idle'
      readFailure.value = null
      void reload()
    },
    { immediate: true },
  )

  // After a write: the answer is shown at once on the card it was for, and the list is read again.
  watch(lastWrite, (written) => {
    if (!written || !sameCard(written.card, card.value)) return
    memos.value = written.change(memos.value)
    void reload()
  })

  return {
    card,
    memos,
    status,
    readFailure,
    lockedReason,
    reload,
    create: (at, input) => cardMemoWriteCreate(at, input, writable),
    update: (at, memoId, input) => cardMemoWriteUpdate(at, memoId, input, writable),
    remove: (at, memoId) => cardMemoWriteRemove(at, memoId, writable),
  }
}
