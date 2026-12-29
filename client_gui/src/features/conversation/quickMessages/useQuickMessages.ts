// State of the chat quick message row: the signed-in account's buttons, which ones are on, and
// the text a send carries. The composer owns one instance; the row component only renders it.
//
// - The list belongs to the account, not to a project: every project shows the same buttons, and nothing here reads or
//   needs a project or a project permission.
// - 'sticky' (Continuous) buttons stay on until pressed again. Their on-state lives in the browser (localStorage), per user
//   only — never on the server, never per project — so it survives F5 and a project switch, and a failed load does not clear it.
// - 'once' (Once) buttons are on for the next send only; the composer calls `consume` after the server accepted it.
//   A chat left while a message of it is not stored yet takes that message's 'once' buttons with it (`park`): they are
//   off in every other chat and on again when it is opened (`unpark`).
// - A failed load hides the row: nothing is appended then, and nothing can be managed.
// - Card 3: once the list is read, the same row always adds / edits / deletes / reorders the user's own buttons. While
//   editing, the buttons do not turn on or off. A deleted sticky button is also dropped from the stored on-state; a reorder
//   that cannot be saved goes back to the previous order — on the server too. Only one reorder is saved at a time: a move
//   made while the previous one is still being saved is ignored ('busy'), so the server always ends with the last order shown.

import { computed, ref, shallowRef } from 'vue'
import {
  createChatQuickMessage,
  deleteChatQuickMessage,
  fetchChatQuickMessages,
  restoreChatQuickMessageOrder,
  saveChatQuickMessageOrder,
  updateChatQuickMessage,
  type QuickMessage,
  type QuickMessageInput,
} from './api'
import { buildQuickBody, type QuickMarkupItem } from './quickMarkup'

export type QuickRowStatus = 'idle' | 'loading' | 'ready' | 'hidden'

/**
 * What a move came to:
 * - 'moved'      the new order is saved (or the button was already there: nothing to save)
 * - 'busy'       the previous order is still being saved; this move was ignored
 * - 'restored'   saving failed and the previous order is back, on the server as well as in the row
 * - 'unrestored' saving failed and the previous order could not be written back either; the row shows the server's order
 * - 'denied'     the row is not shown (not loaded / load failed) or no such button
 */
export type QuickMoveResult = 'moved' | 'busy' | 'restored' | 'unrestored' | 'denied'

export const stickyStorageKey = (userId: string) => `flowgate.user.${userId}.chat.quick-messages.sticky`

export function loadStickyIds(userId: string): number[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(stickyStorageKey(userId)) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter((id): id is number => typeof id === 'number' && Number.isInteger(id)) : []
  } catch {
    return []
  }
}

export function saveStickyIds(userId: string, ids: Iterable<number>): void {
  const list = [...new Set(ids)]
  try {
    if (list.length) localStorage.setItem(stickyStorageKey(userId), JSON.stringify(list))
    else localStorage.removeItem(stickyStorageKey(userId))
  } catch { /* best effort: storage failures never block the row */ }
}

/**
 * The outgoing text: the typed message, then each on quick message (row order) wrapped in its marker block, so the
 * timeline can show only the typed text plus the small titles (card 4). Format and rules: `./quickMarkup`.
 */
export function buildOutgoingText(text: string, items: readonly QuickMarkupItem[]): string {
  return buildQuickBody(text, items)
}

export interface QuickMessagesOptions {
  userId: () => string
  fetch?: () => Promise<QuickMessage[]>
  create?: (input: QuickMessageInput, sortOrder: number) => Promise<QuickMessage>
  update?: (id: number, input: QuickMessageInput) => Promise<QuickMessage>
  remove?: (id: number) => Promise<void>
  saveOrder?: (before: readonly QuickMessage[], order: readonly number[]) => Promise<void>
  /** Writes the old sort_order of every row in `before` back (after a failed saveOrder). */
  restoreOrder?: (before: readonly QuickMessage[]) => Promise<void>
}

/** The once buttons that went with a message: button id -> the press that had turned it on. */
export type QuickPresses = Readonly<Record<number, number>>

const byRow = (a: QuickMessage, b: QuickMessage) => a.sortOrder - b.sortOrder || a.id - b.id

export function useQuickMessages(options: QuickMessagesOptions) {
  const fetchList = options.fetch ?? fetchChatQuickMessages
  const apiCreate = options.create ?? createChatQuickMessage
  const apiUpdate = options.update ?? updateChatQuickMessage
  const apiRemove = options.remove ?? deleteChatQuickMessage
  const apiSaveOrder = options.saveOrder ?? saveChatQuickMessageOrder
  const apiRestoreOrder = options.restoreOrder ?? restoreChatQuickMessageOrder
  const items = shallowRef<readonly QuickMessage[]>([])
  const status = ref<QuickRowStatus>('idle')
  const editing = ref(false)
  /** True while a reorder is being saved (or undone): further moves wait for it to finish by being ignored. */
  const ordering = ref(false)
  const stickyOn = shallowRef<ReadonlySet<number>>(new Set())
  const onceOn = shallowRef<ReadonlySet<number>>(new Set())
  /** Counts the presses that turned a once button on; `onceAt` = the one each button is on by. */
  let presses = 0
  const onceAt = new Map<number, number>()
  /** The presses turned off because their chat was left (press -> button). */
  const parked = new Map<number, number>()
  /** What the unsent messages of the chat on screen carried when it was opened. */
  let opened: readonly QuickPresses[] = []
  let scope: { userId: string } | null = null
  let generation = 0

  const visible = computed(() => status.value === 'ready')
  /** ＋ Add / ✎ Edit / right-click edit: always offered once the user's own list is shown (no project permission). */
  const canEdit = computed(() => visible.value)

  function isOn(item: QuickMessage): boolean {
    return item.kind === 'sticky' ? stickyOn.value.has(item.id) : onceOn.value.has(item.id)
  }

  /** On buttons in row order; empty while the row is hidden (nothing is appended then). */
  const active = computed<QuickMessage[]>(() => (visible.value ? items.value.filter(isOn) : []))

  async function load(): Promise<void> {
    const gen = ++generation
    const userId = options.userId()
    scope = { userId }
    onceOn.value = new Set()
    parked.clear()
    opened = []
    stickyOn.value = new Set(loadStickyIds(userId))
    editing.value = false
    status.value = 'loading'
    try {
      const list = await fetchList()
      if (gen !== generation) return
      items.value = list
      // A sticky button whose row was deleted elsewhere is not kept on in the browser either.
      const known = new Set(list.map((item) => item.id))
      const kept = [...stickyOn.value].filter((id) => known.has(id))
      if (kept.length !== stickyOn.value.size) {
        stickyOn.value = new Set(kept)
        saveStickyIds(userId, kept)
      }
      status.value = 'ready'
    } catch {
      if (gen !== generation) return
      items.value = []
      status.value = 'hidden'
    }
  }

  function toggle(id: number): void {
    if (!visible.value || editing.value) return
    const item = items.value.find((candidate) => candidate.id === id)
    if (!item) return
    if (item.kind === 'sticky') {
      const next = new Set(stickyOn.value)
      if (!next.delete(id)) next.add(id)
      stickyOn.value = next
      if (scope) saveStickyIds(scope.userId, next)
    } else {
      const next = new Set(onceOn.value)
      if (next.delete(id)) forgetParked(id)
      else {
        next.add(id)
        onceAt.set(id, ++presses)
      }
      onceOn.value = next
    }
  }

  /** Alt+1..9: toggles the button at `index` (0-based); false when there is none. */
  function toggleAt(index: number): boolean {
    const item = visible.value ? items.value[index] : undefined
    if (!item) return false
    toggle(item.id)
    return true
  }

  /** The button is decided anew in the chat on screen: its messages do not turn it on again. */
  function forgetParked(id: number): void {
    for (const sent of opened) if (id in sent) parked.delete(sent[id])
  }

  /** The once buttons of `sent` go with a message of the chat on screen, by these presses. */
  function take(sent: readonly QuickMessage[]): QuickPresses {
    const once = sent.filter((item) => item.kind === 'once')
    for (const item of once) forgetParked(item.id)
    return Object.fromEntries(once.map((item) => [item.id, onceAt.get(item.id) ?? 0]))
  }

  /**
   * After an accepted send: the once buttons that went with it turn off (sticky ones stay on). With `by` (what `take`
   * gave at the send) only while on by that same press: another one is for the next message, or another chat's.
   */
  function consume(sent: readonly QuickMessage[], by?: QuickPresses): void {
    const ids = sent.filter((item) => item.kind === 'once' && (!by || (item.id in by && onceAt.get(item.id) === by[item.id]))).map((item) => item.id)
    if (!ids.length) return
    const next = new Set(onceOn.value)
    for (const id of ids) next.delete(id)
    onceOn.value = next
  }

  /** The chat on screen is left; `unsent` = what its messages not stored yet carried. Those buttons turn off. */
  function park(unsent: readonly QuickPresses[]): void {
    opened = []
    const next = new Set(onceOn.value)
    for (const sent of unsent) {
      for (const [key, press] of Object.entries(sent)) {
        const id = Number(key)
        if (onceAt.get(id) === press && next.delete(id)) parked.set(press, id)
      }
    }
    if (next.size !== onceOn.value.size) onceOn.value = next
  }

  /**
   * A chat is opened: what `park` turned off of its messages still `unsent` turns on again, by the press it went with.
   * A button on by another press stays on by that one, and what was parked waits for the next time.
   */
  function unpark(unsent: readonly QuickPresses[]): void {
    opened = unsent
    const next = new Set(onceOn.value)
    for (const sent of unsent) {
      for (const [key, press] of Object.entries(sent)) {
        const id = Number(key)
        if (next.has(id) || !parked.delete(press)) continue
        next.add(id)
        onceAt.set(id, press)
      }
    }
    if (next.size !== onceOn.value.size) onceOn.value = next
  }

  /** On by a press of another chat, over the one an unsent message of this chat went with. */
  function isBorrowed(id: number): boolean {
    return opened.some((sent) => id in sent && parked.has(sent[id]))
  }

  /** ✎ Edit / ✓ Done. Only while the row is shown. */
  function setEditing(value: boolean): void {
    editing.value = value && canEdit.value
  }

  /** The load generation a change starts in; null when nothing is shown. A reload meanwhile makes its result stale. */
  function begin(): { gen: number } | null {
    if (!canEdit.value || !scope) return null
    return { gen: generation }
  }

  /** ＋ Add: the new button goes to the end of the row. Resolves true when it was saved. */
  async function create(input: QuickMessageInput): Promise<boolean> {
    const ctx = begin()
    if (!ctx) return false
    try {
      const sortOrder = items.value.reduce((max, item) => Math.max(max, item.sortOrder), 0) + 1
      const saved = await apiCreate(input, sortOrder)
      if (ctx.gen === generation) items.value = [...items.value, saved].sort(byRow)
      return true
    } catch {
      return false
    }
  }

  /** Changes a button's title / text / kind. Its on-state is dropped when the kind changed (it has a new kind of state). */
  async function update(id: number, input: QuickMessageInput): Promise<boolean> {
    const ctx = begin()
    if (!ctx) return false
    try {
      const saved = await apiUpdate(id, input)
      if (ctx.gen !== generation) return true
      const old = items.value.find((item) => item.id === id)
      items.value = items.value.map((item) => (item.id === id ? saved : item)).sort(byRow)
      if (old && old.kind !== saved.kind) dropOnState(id)
      return true
    } catch {
      return false
    }
  }

  /** Deletes a button; a sticky one is also removed from the stored on-state. Resolves true when it is gone. */
  async function remove(id: number): Promise<boolean> {
    const ctx = begin()
    if (!ctx) return false
    try {
      await apiRemove(id)
    } catch {
      return false
    }
    if (ctx.gen === generation) {
      items.value = items.value.filter((item) => item.id !== id)
      dropOnState(id)
    }
    return true
  }

  function dropOnState(id: number): void {
    for (const [press, button] of parked) if (button === id) parked.delete(press)
    if (stickyOn.value.has(id)) {
      const next = new Set(stickyOn.value)
      next.delete(id)
      stickyOn.value = next
      if (scope) saveStickyIds(scope.userId, next)
    }
    if (onceOn.value.has(id)) {
      const next = new Set(onceOn.value)
      next.delete(id)
      onceOn.value = next
    }
  }

  /**
   * Drag: puts button `id` at 0-based `toIndex` of the row. The new order shows at once and is saved. Only one reorder
   * is in flight at a time — a move made meanwhile is ignored ('busy') — so two saves never overlap and the server
   * ends with the order the row last showed.
   *
   * When saving fails, the saver has already waited for every request of that save to finish, so nothing is still on
   * its way. The previous order is then written back to the server (every row's old sort_order) and shown again
   * ('restored'). Only when even that fails the row shows what the server holds ('unrestored'), never a guess.
   */
  async function move(id: number, toIndex: number): Promise<QuickMoveResult> {
    if (ordering.value) return 'busy'
    const ctx = begin()
    const before = items.value
    const from = before.findIndex((item) => item.id === id)
    if (!ctx || from < 0) return 'denied'
    const target = Math.max(0, Math.min(before.length - 1, toIndex))
    if (target === from) return 'moved'
    const next = [...before]
    next.splice(target, 0, next.splice(from, 1)[0])
    ordering.value = true
    try {
      items.value = next.map((item, index) => ({ ...item, sortOrder: index + 1 }))
      try {
        await apiSaveOrder(before, next.map((item) => item.id))
        return 'moved'
      } catch { /* part of the order may be stored: undo it below */ }
      try {
        await apiRestoreOrder(before)
        if (ctx.gen === generation) {
          // Rows added / removed while saving stay; every other row gets its old position back.
          const old = new Map(before.map((item) => [item.id, item.sortOrder]))
          items.value = items.value.map((item) => ({ ...item, sortOrder: old.get(item.id) ?? item.sortOrder })).sort(byRow)
        }
        return 'restored'
      } catch { /* the server's order is unknown: read it */ }
      try {
        const truth = await fetchList()
        if (ctx.gen === generation) items.value = truth
      } catch { /* the row keeps what it shows; a reload reads the server's order */ }
      return 'unrestored'
    } finally {
      ordering.value = false
    }
  }

  return {
    items, status, visible, active, isOn, load, toggle, toggleAt, take, consume, park, unpark, isBorrowed,
    canEdit, editing, ordering, setEditing, create, update, remove, move,
  }
}

export type QuickMessagesState = ReturnType<typeof useQuickMessages>
