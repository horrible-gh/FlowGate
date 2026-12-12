// Reading and saving the Designer tab visibility and start density (F160-4): the five designer_tab_hidden_* flags and
// designer_start_density of the logged-in person's GET / PATCH /api/v1/me/ui-settings. The server keeps one row per person,
// so every browser of the account shows the same tabs and starts in the same density. What the screen uses is here:
// `hiddenTabs` (true = the tab is turned off) and `startDensity`; this file only fills and saves them.
//
// Same rules as the font size (fontScaleSettings.ts): a change is on screen at once and saved after; saves run one after
// another so a quick run of clicks reaches the server in order, and a value a newer click already replaced is not sent. A
// failed save puts the last saved value of that item back and says so (`saveFailed`). A failed read — the request
// failing, or the server saying it could not read the stored values (`unavailable`) — leaves the screen as it is and
// offers a retry (`loadFailed`). Items never overwrite each other: a save answer confirms only the item it saved, and a
// read answer skips every item that has a save waiting or was changed or confirmed after the read was sent. F163-5: such a
// skipped answer still becomes the item's last known server value unless a save answered after the read was sent (a
// change made while the first read is out, whose save then fails, goes back to what the server holds), and Window ›
// Reset window layout turns tabs on with `resetTabShown`, which saves a tab already shown while its server value is not
// known, so a late read answer does not hide it again.
import { reactive } from 'vue'
import { patchRequest } from '@shared/api'
import { UI_SETTINGS_PATH, type UiSettingsResponse } from '@shared/aiFinishedCardRetention'
import { readUiSettings } from './uiSettingsRead'

/** The five tabs the Designer can hide, in the order the Show tab list draws them. */
export const DESIGNER_TAB_KEYS = ['project', 'file', 'palette', 'conversation', 'git'] as const
export type DesignerTabKey = (typeof DESIGNER_TAB_KEYS)[number]

/** The /me/ui-settings field of each tab (the server's names): true = hidden, default false (shown). */
export const TAB_HIDDEN_FIELDS: Readonly<Record<DesignerTabKey, string>> = Object.freeze({
  project: 'designer_tab_hidden_project',
  file: 'designer_tab_hidden_file',
  palette: 'designer_tab_hidden_palette',
  conversation: 'designer_tab_hidden_conversation',
  git: 'designer_tab_hidden_git',
})

/** The start density field, and the server's list (ui_settings_service.START_DENSITY_DOMAIN), widest first. */
export const START_DENSITY_FIELD = 'designer_start_density'
export const START_DENSITIES = ['wide', 'normal', 'narrow', 'freeform'] as const
export type StartDensity = (typeof START_DENSITIES)[number]
export const START_DENSITY_DEFAULT: StartDensity = 'normal'

/** A start density that came from outside (the server): in the list, else the default. */
export function normalizeStartDensity(value: unknown): StartDensity {
  return START_DENSITIES.find((density) => density === value) ?? START_DENSITY_DEFAULT
}

/** Which tabs are turned off now (true = hidden). Every tab is shown until the saved values arrive. */
export const hiddenTabs = reactive<Record<DesignerTabKey, boolean>>({ project: false, file: false, palette: false, conversation: false, git: false })
/** The density the Designer starts in (a Designer already open keeps the density it has). */
export const startDensity = reactive<{ value: StartDensity }>({ value: START_DENSITY_DEFAULT })

/**
 * What the latest successful read answered for the start density — the choice stored on the server when that read was
 * sent — kept apart from `startDensity`, which a pick in Preferences changes at once. The Designer uses it to put the
 * stored choice on its screen when the opening read arrives late or after a retry, without taking a later pick for it.
 * `reads` counts the successful reads (null `value` until the first). The answer may already hold a pick made in
 * Preferences (the server took the save before it answered the read), which waits for the next opening; the Designer
 * therefore uses the answer only while `startDensityChangeCount()` is still what it was when the Designer opened.
 */
export const startDensityRead = reactive<{ reads: number; value: StartDensity | null }>({ reads: 0, value: null })
// How many times a person changed the start density in Preferences (a save answer or a rollback is not a change).
let startDensityChanges = 0
export function startDensityChangeCount(): number {
  return startDensityChanges
}

export const designerViewSettings = reactive({ loading: false, loaded: false, loadFailed: false, saveFailed: false })

/** The /me/ui-settings envelope plus `unavailable`: settings fields the server could not read (they carry defaults). */
type DesignerViewSettingsResponse = UiSettingsResponse & { unavailable?: unknown }

type ViewKey = DesignerTabKey | 'density'
type ViewValue = boolean | StartDensity
const VIEW_KEYS: readonly ViewKey[] = [...DESIGNER_TAB_KEYS, 'density']
const fieldOf = (key: ViewKey): string => (key === 'density' ? START_DENSITY_FIELD : TAB_HIDDEN_FIELDS[key])

const zeros = (): Record<ViewKey, number> => ({ project: 0, file: 0, palette: 0, conversation: 0, git: 0, density: 0 })
const initial = (): Record<ViewKey, ViewValue> => ({ project: false, file: false, palette: false, conversation: false, git: false, density: START_DENSITY_DEFAULT })
// The last values the server is known to hold (what a failed save goes back to): a save answer, or a read answer when no
// save answered after that read was sent.
const confirmed = initial()
// When a save answer last set `confirmed` (a tick of `clock`); a read sent before that tick does not replace it.
const confirmedAt = zeros()
// Bumped by every change of an item; a save answer goes on screen only while it is still the item's latest change.
const latest = zeros()
// Saves of an item queued and not answered yet; a read answer leaves such an item alone.
const waiting = zeros()
// When an item was last changed or confirmed by a save (a tick of `clock`); a read answer leaves an item touched after
// the read was sent alone.
const touched = zeros()
let clock = 0
let queue: Promise<void> = Promise.resolve()
let reading: Promise<void> | null = null

function valueOnScreen(key: ViewKey): ViewValue {
  return key === 'density' ? startDensity.value : hiddenTabs[key]
}

function putOnScreen(key: ViewKey, value: ViewValue): void {
  if (key === 'density') startDensity.value = normalizeStartDensity(value)
  else hiddenTabs[key] = value === true
}

/** The value of one item in a settings body, or undefined when the body does not carry it (an older server). */
function valueOf(settings: Record<string, unknown> | undefined, key: ViewKey): ViewValue | undefined {
  if (!settings || typeof settings !== 'object') return undefined
  const field = fieldOf(key)
  if (!(field in settings)) return undefined
  return key === 'density' ? normalizeStartDensity(settings[field]) : settings[field] === true
}

/** Whether the server said it could not read the stored value of `key` (the answer then holds the default). */
function unreadable(body: DesignerViewSettingsResponse | undefined, key: ViewKey): boolean {
  const list = body?.unavailable
  return Array.isArray(list) && list.includes(fieldOf(key))
}

/** Reads the saved values onto the screen. Called by the Designer and the Preferences window; one read at a time. */
export function loadDesignerView(): Promise<void> {
  if (reading) return reading
  designerViewSettings.loading = true
  designerViewSettings.loadFailed = false
  const sent = ++clock
  reading = (async () => {
    try {
      const body = await readUiSettings<DesignerViewSettingsResponse>()
      if (VIEW_KEYS.some((key) => unreadable(body, key))) {
        // The stored values could not be read; the defaults in the answer are not the saved choice.
        designerViewSettings.loadFailed = true
        return
      }
      // What the server stored for the start density, whatever the screen value does with it below (a pick in
      // Preferences may keep that off the screen value, yet it is still the choice stored when this read was sent).
      const stored = valueOf(body?.settings, 'density')
      if (stored !== undefined) {
        startDensityRead.value = stored as StartDensity
        startDensityRead.reads += 1
      }
      for (const key of VIEW_KEYS) {
        const value = valueOf(body?.settings, key)
        if (value === undefined) continue
        if (confirmedAt[key] <= sent) confirmed[key] = value
        if (waiting[key] > 0 || touched[key] > sent) continue
        putOnScreen(key, value)
      }
      designerViewSettings.loaded = true
    } catch {
      designerViewSettings.loadFailed = true
    } finally {
      designerViewSettings.loading = false
      reading = null
    }
  })()
  return reading
}

async function persist(key: ViewKey, value: ViewValue, mine: number): Promise<void> {
  try {
    if (mine !== latest[key]) return
    const body = (await patchRequest<DesignerViewSettingsResponse>(UI_SETTINGS_PATH, { [fieldOf(key)]: value }))?.data
    // Only this item is confirmed: the answer's other items may predate a change of theirs still waiting in the queue.
    // The save itself went through, so a fresh read the server could not do still confirms the value sent.
    const saved = unreadable(body, key) ? value : (valueOf(body?.settings, key) ?? value)
    confirmed[key] = saved
    touched[key] = ++clock
    confirmedAt[key] = touched[key]
    if (mine === latest[key]) putOnScreen(key, saved)
  } catch {
    if (mine === latest[key]) {
      putOnScreen(key, confirmed[key])
      // The screen holds the server's value again: a read sent after that value was known may update it.
      touched[key] = confirmedAt[key]
      designerViewSettings.saveFailed = true
    }
  } finally {
    waiting[key] -= 1
  }
}

/** Puts an item's value on screen at once and saves it. */
function setView(key: ViewKey, value: ViewValue): void {
  if (valueOnScreen(key) === value) return
  putOnScreen(key, value)
  queueSave(key, value)
}

/** Queues a save of the value now on screen. */
function queueSave(key: ViewKey, value: ViewValue): void {
  designerViewSettings.saveFailed = false
  const mine = ++latest[key]
  waiting[key] += 1
  touched[key] = ++clock
  queue = queue.then(() => persist(key, value, mine))
}

/** Turns a tab off (`hidden` true) or on: the Designer shows or drops it at once. */
export function setTabHidden(tab: DesignerTabKey, hidden: boolean): void {
  setView(tab, hidden)
}

/**
 * Window › Reset window layout turns a tab on (F163-5). Like `setTabHidden(tab, false)`, but a tab already shown on screen
 * is saved too while its server value is not known (the read on its way, failed or not sent yet), so a late read answer
 * does not hide it again and the server ends with it shown. Nothing is sent for a tab the server is known to show.
 */
export function resetTabShown(tab: DesignerTabKey): void {
  if (hiddenTabs[tab]) {
    setView(tab, false)
    return
  }
  const known = designerViewSettings.loaded && !designerViewSettings.loading
  if (known && waiting[tab] === 0 && confirmed[tab] === false) return
  queueSave(tab, false)
}

/** The density the Designer starts in the next time it opens. */
export function setStartDensity(density: StartDensity): void {
  const next = normalizeStartDensity(density)
  if (startDensity.value !== next) startDensityChanges += 1
  setView('density', next)
}

/** For tests: back to the state of a fresh page. */
export function resetDesignerViewSettingsForTest(): void {
  const first = initial()
  for (const key of VIEW_KEYS) {
    confirmed[key] = first[key]
    confirmedAt[key] = 0
    latest[key] = 0
    waiting[key] = 0
    touched[key] = 0
    putOnScreen(key, first[key])
  }
  clock = 0
  startDensityChanges = 0
  Object.assign(startDensityRead, { reads: 0, value: null })
  Object.assign(designerViewSettings, { loading: false, loaded: false, loadFailed: false, saveFailed: false })
  queue = Promise.resolve()
  reading = null
}
