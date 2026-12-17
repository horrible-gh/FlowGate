// reading and saving the right Dock's tab order and the tools out in a floating window — the two fields
// `designer_right_tab_order` / `designer_right_tab_floating` of the logged-in person's GET / PATCH /api/v1/me/ui-settings
//What the screen uses is `rightDockTools` (shell/rightDockTools.ts), connected through `connectRightDockScreen`; this file only fills and saves it.
//
// Same rules as designerViewSettings.ts: a change is on screen at once and saved after; saves run one after another so a
// quick run of drags reaches the server in order, and a value a newer change already replaced is not sent. A failed save
// puts the last value the server is known to hold back (`saveFailed`). A failed read leaves the screen as it is
// (`loadFailed`). Items never overwrite each other: a save answer confirms only the item it saved. A read answer never
// changes the screen of an item that has a save waiting or was changed or confirmed after the read was sent, yet it still
// becomes that item's last known server value unless a save answered after the read was sent — so a change made while
// the first read is out, whose save then fails, goes back to what the server holds, not to the default. An answer without
// the fields (an older server) leaves the defaults and is not an error; a stored value against the rules is its default
// (rightDockTools `…FromField`).
//
// A change is seen by watching `rightDockTools` (the Dock's drag, 「오른쪽 탭으로」, Window › Reset window layout all change
// it there), so the callers do not save anything themselves. What this file puts on screen itself is not saved again.
// Window › Reset window layout also calls `saveRightDockReset()`: an item already at its default on screen is saved
// anyway while the server's value is not known, so a late read cannot bring the old value back.
import { reactive, watch, type WatchStopHandle } from 'vue'
import { patchRequest } from '@shared/api'
import { UI_SETTINGS_PATH, type UiSettingsResponse } from '@shared/aiFinishedCardRetention'
import { readUiSettings } from './uiSettingsRead'

/** The /me/ui-settings fields (the server's names). */
export const RIGHT_TAB_ORDER_FIELD = 'designer_right_tab_order'
export const RIGHT_TAB_FLOATING_FIELD = 'designer_right_tab_floating'

export const rightDockSettings = reactive({ loading: false, loaded: false, loadFailed: false, saveFailed: false })

type RightDockSettingsResponse = UiSettingsResponse & { unavailable?: unknown }

export type RightDockItem = 'order' | 'floating'
type ItemKey = RightDockItem
const ITEM_KEYS: readonly ItemKey[] = ['order', 'floating']
const FIELDS: Readonly<Record<ItemKey, string>> = Object.freeze({ order: RIGHT_TAB_ORDER_FIELD, floating: RIGHT_TAB_FLOATING_FIELD })

/** The screen state this file fills and saves, in the stored (field) forms. The Designer connects it. */
export interface RightDockScreen {
  /** The first value of an item. */
  defaultOf(key: RightDockItem): string
  /** A stored value in its normal form (against the rules = the default). */
  normalize(key: RightDockItem, value: unknown): string
  /** The value of an item on screen (read reactively: a change of it is a person's change). */
  read(key: RightDockItem): string
  /** Puts a value on screen. */
  write(key: RightDockItem, value: string): void
}

let screen: RightDockScreen | null = null
let stopWatching: WatchStopHandle[] = []

function connected(): RightDockScreen {
  if (!screen) throw new Error('rightDockSettings: no right Dock screen is connected')
  return screen
}

// Values are kept in their stored (field) form, so two values compare as strings.
const defaults = (): Record<ItemKey, string> => ({
  order: screen?.defaultOf('order') ?? '',
  floating: screen?.defaultOf('floating') ?? '',
})
const zeros = (): Record<ItemKey, number> => ({ order: 0, floating: 0 })
// The last values the server is known to hold (what a failed save goes back to): a save answer, or a read answer when no
// save answered after that read was sent.
const confirmed = defaults()
// When a save answer last set `confirmed` (a tick of `clock`); a read sent before that tick does not replace it.
const confirmedAt = zeros()
// What is on screen as far as this file knows; a screen value that differs is a person's change, to be saved.
const shown = defaults()
// Bumped by every change of an item; a save answer goes on screen only while it is still the item's latest change.
const latest = zeros()
// Saves of an item queued and not answered yet; a read answer leaves the screen of such an item alone.
const waiting = zeros()
// When the screen value of an item was last decided by a change or a save answer (a tick of `clock`); a read answer
// leaves the screen of an item decided after the read was sent alone.
const touched = zeros()
let clock = 0
// Bumped when another person logs in: answers to what the earlier person sent no longer touch anything.
let generation = 0
let queue: Promise<void> = Promise.resolve()
let reading: Promise<void> | null = null
// Bumped by every read sent (and by a new person); only the latest read clears `reading`.
let readCount = 0

/** A stored value in its normal form (against the rules = the default). */
function normalize(key: ItemKey, value: unknown): string {
  return connected().normalize(key, value)
}

function valueOnScreen(key: ItemKey): string {
  return screen ? screen.read(key) : shown[key]
}

/** Puts a value on screen without saving it. */
function putOnScreen(key: ItemKey, value: string): void {
  shown[key] = value
  screen?.write(key, value)
}

/** The value of one item in a settings body, or undefined when the body does not carry it (an older server). */
function valueOf(settings: Record<string, unknown> | undefined, key: ItemKey): string | undefined {
  if (!settings || typeof settings !== 'object') return undefined
  const field = FIELDS[key]
  if (!(field in settings)) return undefined
  return normalize(key, settings[field])
}

/** Whether the server said it could not read the stored value of `key` (the answer then holds the default). */
function unreadable(body: RightDockSettingsResponse | undefined, key: ItemKey): boolean {
  const list = body?.unavailable
  return Array.isArray(list) && list.includes(FIELDS[key])
}

/**
 * Sends one read. `fresh`: a new GET of its own, never the one another reader already has on its way — after another
 * person logged in that one may still be the earlier person's.
 */
function startRead(fresh: boolean): Promise<void> {
  rightDockSettings.loading = true
  rightDockSettings.loadFailed = false
  const sent = ++clock
  const mine = generation
  const seq = ++readCount
  reading = (async () => {
    try {
      const body = await readUiSettings<RightDockSettingsResponse>({ fresh })
      if (mine !== generation) return
      if (ITEM_KEYS.some((key) => unreadable(body, key))) {
        // The stored values could not be read; the defaults in the answer are not the saved choice.
        rightDockSettings.loadFailed = true
        return
      }
      for (const key of ITEM_KEYS) {
        const value = valueOf(body?.settings, key)
        if (value === undefined) continue
        // What the server held when the read was sent, unless a save answered since: what a failed save goes back to.
        if (confirmedAt[key] <= sent) confirmed[key] = value
        // The screen keeps a change still being saved or made after the read was sent.
        if (waiting[key] > 0 || touched[key] > sent) continue
        putOnScreen(key, value)
      }
      rightDockSettings.loaded = true
    } catch {
      if (mine === generation) rightDockSettings.loadFailed = true
    } finally {
      if (seq === readCount) {
        rightDockSettings.loading = false
        reading = null
      }
    }
  })()
  return reading
}

/** Reads the saved order and floating tools onto the screen. Called when the Designer opens; one read at a time. */
export function loadRightDockSettings(): Promise<void> {
  return reading ?? startRead(false)
}

/**
 * Another person logged in on this screen: their values are read with a GET of their own (a read the earlier person
 * still had on its way is not shared). Until it answers the screen shows the defaults (not saved), and what the earlier
 * person still had on its way no longer changes the screen or is sent.
 */
export function reloadRightDockSettings(): Promise<void> {
  generation += 1
  readCount += 1
  reading = null
  Object.assign(rightDockSettings, { loading: false, loaded: false, loadFailed: false, saveFailed: false })
  const first = defaults()
  for (const key of ITEM_KEYS) {
    latest[key] += 1
    waiting[key] = 0
    touched[key] = 0
    confirmedAt[key] = 0
    confirmed[key] = first[key]
    putOnScreen(key, first[key])
  }
  return startRead(true)
}

async function persist(key: ItemKey, value: string, mine: number, gen: number): Promise<void> {
  try {
    if (gen !== generation || mine !== latest[key]) return
    const body = (await patchRequest<RightDockSettingsResponse>(UI_SETTINGS_PATH, { [FIELDS[key]]: value }))?.data
    if (gen !== generation) return
    // Only this item is confirmed: the answer's other item may predate a change of its own still waiting in the queue.
    const saved = unreadable(body, key) ? value : (valueOf(body?.settings, key) ?? value)
    confirmed[key] = saved
    touched[key] = ++clock
    confirmedAt[key] = touched[key]
    if (mine === latest[key]) putOnScreen(key, saved)
  } catch {
    if (gen === generation && mine === latest[key]) {
      putOnScreen(key, confirmed[key])
      // The screen holds the server's value again: a read sent after that value was known may update it.
      touched[key] = confirmedAt[key]
      rightDockSettings.saveFailed = true
    }
  } finally {
    if (gen === generation) waiting[key] -= 1
  }
}

/** Queues a save of the value now on screen. */
function queueSave(key: ItemKey, value: string): void {
  rightDockSettings.saveFailed = false
  const mine = ++latest[key]
  const gen = generation
  waiting[key] += 1
  touched[key] = ++clock
  queue = queue.then(() => persist(key, value, mine, gen))
}

/** The screen value of an item changed: saved unless it is what this file put there itself. */
function onScreenChange(key: ItemKey): void {
  const value = valueOnScreen(key)
  if (value === shown[key]) return
  shown[key] = value
  queueSave(key, value)
}

/**
 * Window › Reset window layout has just put the defaults on screen (rightDockTools `resetRightDockTools`). An item that
 * changed was seen and queued already. An item that was at its default already is not a change, yet the server may hold
 * another value while the read is on its way, after it failed, or before the new person's read answered: the default is
 * then saved anyway, so a late read answer does not bring the old value back and the server ends at the default too.
 * Nothing is sent for an item the server is known to hold at its default.
 */
export function saveRightDockReset(): void {
  const known = rightDockSettings.loaded && !rightDockSettings.loading
  for (const key of ITEM_KEYS) {
    const value = valueOnScreen(key)
    if (value !== shown[key]) {
      onScreenChange(key)
      continue
    }
    if (known && waiting[key] === 0 && confirmed[key] === value) continue
    queueSave(key, value)
  }
}

/** Connects the screen state this file fills and saves (the Designer's `rightDockTools`); a later call replaces it. */
export function connectRightDockScreen(next: RightDockScreen): void {
  for (const stop of stopWatching) stop()
  screen = next
  const first = defaults()
  for (const key of ITEM_KEYS) {
    confirmed[key] = first[key]
    shown[key] = next.read(key)
  }
  // `sync`: a value this file puts on screen is seen while `shown` already holds it, so it is never taken for a change.
  stopWatching = ITEM_KEYS.map((key) => watch(() => next.read(key), () => onScreenChange(key), { flush: 'sync' }))
}

/** For tests: back to the state of a fresh page (the screen goes back to the defaults without a save). */
export function resetRightDockSettingsForTest(): void {
  generation += 1
  const first = defaults()
  for (const key of ITEM_KEYS) {
    confirmed[key] = first[key]
    confirmedAt[key] = 0
    latest[key] = 0
    waiting[key] = 0
    touched[key] = 0
    putOnScreen(key, first[key])
  }
  clock = 0
  Object.assign(rightDockSettings, { loading: false, loaded: false, loadFailed: false, saveFailed: false })
  queue = Promise.resolve()
  reading = null
  readCount = 0
}
