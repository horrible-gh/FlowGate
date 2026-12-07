// Reading and saving the Designer font size (F160-3): the six designer_font_scale_* fields of the logged-in person's
// GET / PATCH /api/v1/me/ui-settings. The server keeps one row per person, so every browser of the account shows the
// same sizes. The values on screen are core/display/fontScale.ts's; this file only fills and saves them.
//
// A change is on screen at once and saved after; saves run one after another so a quick run of clicks reaches the
// server in order, and a value a newer click already replaced is not sent. A failed save puts the last saved value of
// that row back and says so (`saveFailed`). A failed read — the request failing, or the server saying it could not
// read the stored sizes (`unavailable`) — leaves the screen as it is and offers a retry (`loadFailed`).
//
// Rows never overwrite each other: a save answer confirms only the row it saved (the other rows in that answer may be
// older than a change still waiting in the queue), and a read answer skips every row that has a save waiting or that
// was changed or confirmed after the read was sent.
import { reactive } from 'vue'
import { patchRequest } from '@shared/api'
import { UI_SETTINGS_PATH, type UiSettingsResponse } from '@shared/aiFinishedCardRetention'
import { readUiSettings } from './uiSettingsRead'
import {
  FONT_SCALE_AREAS,
  FONT_SCALE_DEFAULT,
  FONT_SCALE_FIELDS,
  fontScale,
  normalizeFontScale,
  setFontScaleValues,
  type FontScaleArea,
  type FontScaleStep,
} from '@/core/display/fontScale'

/** The /me/ui-settings envelope plus `unavailable`: settings fields the server could not read (they carry defaults). */
type FontScaleSettingsResponse = UiSettingsResponse & { unavailable?: unknown }

export const fontScaleSettings = reactive({ loading: false, loaded: false, loadFailed: false, saveFailed: false })

const zeros = (): Record<FontScaleArea, number> => ({ all: 0, chat: 0, document: 0, panel: 0, code: 0, terminal: 0 })
// The last values the server confirmed (what a failed save goes back to).
const confirmed: Record<FontScaleArea, FontScaleStep> = { all: 100, chat: 100, document: 100, panel: 100, code: 100, terminal: 100 }
// Bumped by every change of a row; a save answer goes on screen only while it is still the row's latest change.
const latest = zeros()
// Saves of a row queued and not answered yet; a read answer leaves such a row alone.
const waiting = zeros()
// When a row was last changed or confirmed by a save (a tick of `clock`); a read answer leaves a row touched after
// the read was sent alone.
const touched = zeros()
let clock = 0
let queue: Promise<void> = Promise.resolve()
let reading: Promise<void> | null = null

/** The six values of a settings body (absent fields are left out). */
function valuesOf(settings: Record<string, unknown> | undefined): Partial<Record<FontScaleArea, FontScaleStep>> {
  const values: Partial<Record<FontScaleArea, FontScaleStep>> = {}
  if (!settings || typeof settings !== 'object') return values
  for (const area of FONT_SCALE_AREAS) {
    const field = FONT_SCALE_FIELDS[area]
    if (field in settings) values[area] = normalizeFontScale(settings[field])
  }
  return values
}

/** Whether the server said it could not read the stored value of `area` (the answer then holds the default). */
function unreadable(body: FontScaleSettingsResponse | undefined, area: FontScaleArea): boolean {
  const list = body?.unavailable
  return Array.isArray(list) && list.includes(FONT_SCALE_FIELDS[area])
}

/** Reads the saved values onto the screen. Called by the Designer and the Preferences window; one read at a time. */
export function loadFontScale(): Promise<void> {
  if (reading) return reading
  fontScaleSettings.loading = true
  fontScaleSettings.loadFailed = false
  const sent = ++clock
  reading = (async () => {
    try {
      // Shared with the tab visibility / start density read (designerViewSettings.ts): one request for both.
      const body = await readUiSettings<FontScaleSettingsResponse>()
      if (FONT_SCALE_AREAS.some((area) => unreadable(body, area))) {
        // The stored sizes could not be read; the defaults in the answer are not the saved values.
        fontScaleSettings.loadFailed = true
        return
      }
      const values = valuesOf(body?.settings)
      for (const area of FONT_SCALE_AREAS) {
        const value = values[area]
        if (value === undefined || waiting[area] > 0 || touched[area] > sent) continue
        confirmed[area] = value
        fontScale[area] = value
      }
      fontScaleSettings.loaded = true
    } catch {
      fontScaleSettings.loadFailed = true
    } finally {
      fontScaleSettings.loading = false
      reading = null
    }
  })()
  return reading
}

async function persist(area: FontScaleArea, value: FontScaleStep, mine: number): Promise<void> {
  try {
    if (mine !== latest[area]) return
    const body = (await patchRequest<FontScaleSettingsResponse>(UI_SETTINGS_PATH, { [FONT_SCALE_FIELDS[area]]: value }))?.data
    // Only this row is confirmed: the answer's other rows may predate a change of theirs still waiting in the queue.
    // The save itself went through, so a fresh read the server could not do still confirms the value sent.
    const saved = unreadable(body, area) ? value : (valuesOf(body?.settings)[area] ?? value)
    confirmed[area] = saved
    touched[area] = ++clock
    if (mine === latest[area]) fontScale[area] = saved
  } catch {
    if (mine === latest[area]) {
      fontScale[area] = confirmed[area]
      touched[area] = ++clock
      fontScaleSettings.saveFailed = true
    }
  } finally {
    waiting[area] -= 1
  }
}

/** Puts a row's value on screen at once and saves it. */
export function setFontScale(area: FontScaleArea, value: FontScaleStep): void {
  const next = normalizeFontScale(value)
  if (fontScale[area] === next) return
  fontScale[area] = next
  fontScaleSettings.saveFailed = false
  const mine = ++latest[area]
  waiting[area] += 1
  touched[area] = ++clock
  queue = queue.then(() => persist(area, next, mine))
}

/** [원래대로] of one row (100%). */
export function resetFontScale(area: FontScaleArea): void {
  setFontScale(area, FONT_SCALE_DEFAULT)
}

/** 「글꼴 모두 원래대로」: every row to 100%. */
export function resetAllFontScale(): void {
  for (const area of FONT_SCALE_AREAS) resetFontScale(area)
}

/** For tests: back to the state of a fresh page. */
export function resetFontScaleSettingsForTest(): void {
  for (const area of FONT_SCALE_AREAS) {
    confirmed[area] = FONT_SCALE_DEFAULT
    latest[area] = 0
    waiting[area] = 0
    touched[area] = 0
  }
  clock = 0
  setFontScaleValues({ all: 100, chat: 100, document: 100, panel: 100, code: 100, terminal: 100 })
  Object.assign(fontScaleSettings, { loading: false, loaded: false, loadFailed: false, saveFailed: false })
  queue = Promise.resolve()
  reading = null
}
