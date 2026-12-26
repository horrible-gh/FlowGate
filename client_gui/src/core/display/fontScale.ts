// Designer font size: the six values the Preferences window sets and the one place every screen part
// reads them from. Pure state and arithmetic — no API, no screen. Reading and saving live in
// core/display/fontScaleSettings.ts.
//
// The values are percentages from one closed list (the server's `domain()` holds the same list). They are applied as
// CSS `zoom`, because the Designer's text is fixed px everywhere: a zoom on an area's outermost box scales every
// 12px / 11px inside it by the same ratio.
//
// - The overall scale (`all`) zooms the whole Designer (DesignerShell's root: header, menus, toolbar, taskbar, docks) and the windows
//   the Designer opens (ModelessShell's title bar and body), only while a Designer is on screen (`uiZoom`).
// - An area value (`chat` / `document` / `panel` / `code`) zooms that area's outermost box; it multiplies with overall scale.
// - The terminal is not zoomed: xterm.js draws on a canvas, so its `fontSize` becomes 13 × overall scale × terminal scale.
// - The Canvas cards are left to the Canvas zoom: the Canvas area undoes overall scale (`unzoomStyle`).
//
// A popup placed from viewport coordinates (getBoundingClientRect, clientX) inside a zoomed box must divide those px by
// the box's zoom (`zoomOf`), or it lands off by that ratio. A popup teleported to <body> (components/ui Dropdown,
// Tooltip, ContextMenu, FloatingTip, the Inspector ⚙ window, …) carries overall scale itself (`popupZoom`) and divides its
// viewport-px place by it (`popupPx`).
import { computed, reactive } from 'vue'
import { designerHidden } from '../overlay/panes'

export const FONT_SCALE_STEPS = [85, 90, 100, 110, 120, 135, 150] as const
export type FontScaleStep = (typeof FONT_SCALE_STEPS)[number]
export const FONT_SCALE_DEFAULT: FontScaleStep = 100

/** The Preferences window's rows, in display order. */
export const FONT_SCALE_AREAS = ['all', 'chat', 'document', 'panel', 'code', 'terminal'] as const
export type FontScaleArea = (typeof FONT_SCALE_AREAS)[number]
/** The areas applied as a zoom on their outermost box. */
export type FontScaleRegion = 'chat' | 'document' | 'panel' | 'code'

/** The /me/ui-settings field of each row (the server's names). */
export const FONT_SCALE_FIELDS: Readonly<Record<FontScaleArea, string>> = Object.freeze({
  all: 'designer_font_scale_all',
  chat: 'designer_font_scale_chat',
  document: 'designer_font_scale_document',
  panel: 'designer_font_scale_panel',
  code: 'designer_font_scale_code',
  terminal: 'designer_font_scale_terminal',
})

/** The body text size of each area at 100% (the approximate px base); overall scale shows the Designer's 12px. */
export const FONT_SCALE_BASE_PX: Readonly<Record<FontScaleArea, number>> = Object.freeze({
  all: 12,
  chat: 12,
  document: 13,
  panel: 12,
  code: 12,
  terminal: 13,
})

/** xterm.js `fontSize` at 100% (it was fixed at 13). */
export const TERMINAL_BASE_FONT_SIZE = 13

/** A value from outside (a stored setting, a click) as one of the steps; anything else is the default. */
export function normalizeFontScale(value: unknown): FontScaleStep {
  return FONT_SCALE_STEPS.includes(value as FontScaleStep) ? (value as FontScaleStep) : FONT_SCALE_DEFAULT
}

/** The neighbouring step (`direction` -1 / +1), held at the ends. */
export function stepFontScale(value: FontScaleStep, direction: -1 | 1): FontScaleStep {
  const index = FONT_SCALE_STEPS.indexOf(value)
  const next = Math.max(0, Math.min(FONT_SCALE_STEPS.length - 1, (index < 0 ? FONT_SCALE_STEPS.indexOf(FONT_SCALE_DEFAULT) : index) + direction))
  return FONT_SCALE_STEPS[next]
}

function defaults(): Record<FontScaleArea, FontScaleStep> {
  return { all: 100, chat: 100, document: 100, panel: 100, code: 100, terminal: 100 }
}

/** The values on screen now (the Preferences window writes them, every area reads them). */
export const fontScale = reactive<Record<FontScaleArea, FontScaleStep>>(defaults())

/** Puts values read from the server (or a reset) on screen; a missing or strange value is the default. */
export function setFontScaleValues(values: Partial<Record<FontScaleArea, unknown>>): void {
  for (const area of FONT_SCALE_AREAS) if (area in values) fontScale[area] = normalizeFontScale(values[area])
}

// How many Designers are on screen. The overall scale applies to the Designer and to the windows it opens, so it stays 1 elsewhere.
const designer = reactive({ count: 0 })

/** A Designer came on screen; the returned function takes it away again (once). */
export function enterDesignerFontScale(): () => void {
  designer.count += 1
  let left = false
  return () => {
    if (left) return
    left = true
    designer.count = Math.max(0, designer.count - 1)
  }
}

/** The current overall zoom: the overall scale value while a Designer is on screen, else 1. */
export const uiZoom = computed(() => (designer.count > 0 ? fontScale.all / 100 : 1))

/** An area's own zoom (multiplies with overall scale, which its ancestor already carries). */
export function areaZoom(area: FontScaleRegion): number {
  return fontScale[area] / 100
}

/** A `zoom` style, or none at 1 (an element never gets a zoom it does not need). */
export function zoomStyle(zoom: number): Record<string, string> {
  return Math.abs(zoom - 1) < 1e-6 ? {} : { zoom: String(zoom) }
}

/** The style of an area's outermost box. */
export function areaZoomStyle(area: FontScaleRegion): Record<string, string> {
  return zoomStyle(areaZoom(area))
}

/** The style of a box inside the zoomed Designer that must stay at 1 (the Canvas, the terminal's place). */
export function unzoomStyle(): Record<string, string> {
  return zoomStyle(1 / uiZoom.value)
}

/**
 * The zoom of a box teleported to <body> from the Designer — a popup, a tip, a menu, the parts of a floating window — so
 * it reads like the Designer it was opened from: overall scale (1 with no Designer on screen, and over another tab of the
 * workspace). Its place is still worked out in viewport px from its anchor's getBoundingClientRect; `popupPx` turns such
 * a px into its own `left` / `top` / `width`.
 */
export function popupZoom(): number {
  return designerHidden() ? 1 : uiZoom.value
}

/** A viewport px as the CSS px of a box drawn at `zoom` (a fixed box's `left: Lpx` lands at L × zoom). */
export function popupPx(viewportPx: number, zoom: number = popupZoom()): string {
  return `${viewportPx / zoom}px`
}

/** The terminal's xterm.js `fontSize`: 13 × overall scale × terminal scale, a whole px. */
export const terminalFontSize = computed(() => Math.round(TERMINAL_BASE_FONT_SIZE * uiZoom.value * (fontScale.terminal / 100)))

/**
 * The approximate pixel size of a row with the values on screen: base × overall scale × the row's value (the overall scale's own row: base × overall scale), to one
 * decimal. The overall scale value counts as set even with no Designer open, since the row describes the Designer.
 */
export function approximatePx(area: FontScaleArea): number {
  const all = fontScale.all / 100
  const own = area === 'all' ? 1 : fontScale[area] / 100
  return Math.round(FONT_SCALE_BASE_PX[area] * all * own * 10) / 10
}

/**
 * The CSS zoom an element is drawn at (its own and every ancestor's). Viewport px (getBoundingClientRect, clientX,
 * innerWidth) divided by this are the px a `left` / `top` / `width` inside it takes.
 */
export function zoomOf(element: Element | null | undefined): number {
  if (!element) return 1
  const current = (element as Element & { currentCSSZoom?: unknown }).currentCSSZoom
  if (typeof current === 'number' && Number.isFinite(current) && current > 0) return current
  let zoom = 1
  if (typeof getComputedStyle !== 'function') return zoom
  for (let node: Element | null = element; node; node = node.parentElement) {
    const value = Number.parseFloat(getComputedStyle(node).zoom)
    if (Number.isFinite(value) && value > 0) zoom *= value
  }
  return zoom
}

/** Reads every value, so a computed that measures zoom with `zoomOf` runs again when a value changes. */
export function trackFontScale(): number {
  return uiZoom.value * fontScale.chat * fontScale.document * fontScale.panel * fontScale.code * fontScale.terminal
}
