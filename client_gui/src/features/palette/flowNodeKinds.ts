// display table of Node kind / state keys: the
// i18n key, glyph and accent of each known key. Keys are open: anything not listed renders as
// the default 'unknown' kind (muted accent), and an unknown state shows no state at all —
// a new key from a future server never breaks the Canvas. The key lists must match
// designer.center.node_kinds / node_states in ko / en / ja (structure.0026).

export const FLOW_NODE_KINDS = [
  'requirement',
  'research',
  'task',
  'test',
  'approval',
  'exec',
  'design',
  'memo',
  'subflow',
  'subflow_start',
  'subflow_end',
] as const

export const FLOW_NODE_STATES = ['draft', 'in_progress', 'review', 'done', 'blocked'] as const

export type FlowNodeKindKey = (typeof FLOW_NODE_KINDS)[number] | 'unknown'
export type FlowNodeStateKey = (typeof FLOW_NODE_STATES)[number]
export type FlowNodeStateTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

export interface FlowNodeKindDisplay {
  key: FlowNodeKindKey
  /** SVG path data on a 24x24 box, drawn with stroke="currentColor" (03-designer-shell glyphs). */
  icon: string
  /** Kind color of the card frame, head row and icon box (03-designer-shell `--c`). */
  accent: string
}

export interface FlowNodeStateDisplay {
  key: FlowNodeStateKey
  tone: FlowNodeStateTone
}

/** The one color of a subflow card, its start and its end. */
export const SUBFLOW_ACCENT = '#b5d143'

// Colors and glyphs follow 03-designer-shell. design / memo / unknown are not on its Canvas:
// design takes the deck palette's purple, memo the deck's memo palette card, unknown the deck's
// muted text color. Every design card (Canvas and Palette) uses this one
// purple (the theme's --fg2-purple).
const KIND_TABLE: Record<FlowNodeKindKey, Omit<FlowNodeKindDisplay, 'key'>> = {
  requirement: { icon: 'M4 5h16v14H4z M7 9h10 M7 13h7', accent: '#3b82f6' },
  research: { icon: 'M5 10a5 5 0 1 0 10 0a5 5 0 1 0-10 0z M14 14l6 6', accent: '#22c98c' },
  task: { icon: 'M14 6l4 4l-8 8H6v-4l8-8z M12 8l4 4', accent: '#f59e0b' },
  test: { icon: 'M9 3h6 M10 3v6l-5 9h14l-5-9V3 M8 15h8', accent: '#ec4899' },
  // ?? card: the Palette `confirm` card's user glyph (palette/paletteIcons.ts `user`; the Canvas does not import the Palette).
  approval: { icon: 'M8 8a4 4 0 1 0 8 0a4 4 0 1 0 -8 0z M4 21a8 8 0 0 1 16 0', accent: '#22c98c' },
  // The command card (Run): the Palette `play` glyph (palette/paletteIcons.ts; the Canvas does not import the Palette).
  exec: { icon: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0 -18 0z M10 8l6 4-6 4V8Z', accent: '#15c9d4' },
  design: {
    icon: 'M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M8 21h8 M12 17v4',
    accent: '#9b72ff',
  },
  memo: { icon: 'M5 4h14v16H5z M8 8h8 M8 12h8 M8 16h5', accent: '#9aa8ba' },
  // A subflow card (the Palette `layers` glyph) and the start / end cards of its inside: one color for the three.
  subflow: { icon: 'M12 3l8 4-8 4-8-4 8-4Z M4 12l8 4 8-4M4 17l8 4 8-4', accent: SUBFLOW_ACCENT },
  subflow_start: { icon: 'M4 4v16 M8 12h12 M15 7l5 5-5 5', accent: SUBFLOW_ACCENT },
  subflow_end: { icon: 'M4 12h12 M11 7l5 5-5 5 M20 4v16', accent: SUBFLOW_ACCENT },
  unknown: { icon: 'M5 5h14v14H5z', accent: '#7f95ad' },
}

/**
 * the Hold mark of a held card (R): a stop-sign like glyph, an open palm inside a round frame.
 * Same glyph format as the kinds (24x24 path, stroke="currentColor").
 */
export const FLOW_NODE_HOLD_ICON =
  'M12 2.5a9.5 9.5 0 1 0 0 19a9.5 9.5 0 1 0 0-19z ' +
  'M9.5 11.5V8 M11.5 11V6.8 M13.5 11V7.3 M15.5 12V8.8 ' +
  'M15.5 12v1.8a3.7 3.7 0 0 1-3.7 3.7h-.6a3.4 3.4 0 0 1-2.8-1.5L6.9 13.3a1 1 0 0 1 1.6-1.2l1 1.2V11.5'

const STATE_TONES: Record<FlowNodeStateKey, FlowNodeStateTone> = {
  draft: 'neutral',
  in_progress: 'info',
  review: 'warning',
  done: 'success',
  blocked: 'danger',
}

function isKnown<T extends string>(list: readonly T[], value: string): value is T {
  return (list as readonly string[]).includes(value)
}

/**
 * v7 (0035 insp.js iconOf / colorOf): a Bug (B) root — a requirement Node whose document is a B — takes the bug
 * glyph and the red accent. One rule for the Canvas card head and the Inspector header.
 */
const BUG_KIND = { icon: 'M8 8a4 4 0 0 1 8 0v7a4 4 0 0 1-8 0Z M4 12h4M16 12h4M5 7l3 2M19 7l-3 2M5 18l3-2M19 18l-3-2', accent: '#ef4444' }

/** i18n key of the Bug name (the requirement kind with a B document). */
const BUG_LABEL_KEY = 'gui.designer.inspector.header.kind_bug'

const isBugRoot = (key: FlowNodeKindKey, docType?: string | null) => key === 'requirement' && designDocType(docType) === 'B'

/**
 * Display of a Node kind. A design Node with a known document type
 * (D / P / L / DB) takes that type's own glyph, so the four Design cards are told apart at a glance
 * while they keep the one design purple. A requirement Node with a B document
 * is drawn as a Bug (its key stays 'requirement').
 */
export function flowNodeKindDisplay(kind: string, docType?: string | null): FlowNodeKindDisplay {
  const key: FlowNodeKindKey = isKnown(FLOW_NODE_KINDS, kind) ? kind : 'unknown'
  if (isBugRoot(key, docType)) return { key, ...BUG_KIND }
  const designIcon = key === 'design' ? DESIGN_DOC_TYPE_ICONS[designDocType(docType)] : undefined
  return { key, ...KIND_TABLE[key], ...(designIcon ? { icon: designIcon } : {}) }
}

/**
 * the four design document types share the 'design' kind; on the Canvas
 * each is named like its Palette card (gui.designer.palette.items.<key>), not just "설계".
 */
export const DESIGN_DOC_TYPE_LABELS: Readonly<Record<string, string>> = {
  D: 'basic_design',
  P: 'protocol',
  L: 'logic',
  DB: 'db_design',
}

/**
 * the glyph of each design document type — the same drawings as its
 * Palette card (palette/paletteIcons.ts monitor / flow / logic / database; the Canvas does not
 * import the Palette). Other design types (DS, none) keep the 'design' glyph.
 */
export const DESIGN_DOC_TYPE_ICONS: Readonly<Record<string, string>> = {
  D: 'M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1 -2 2h-14a2 2 0 0 1 -2 -2v-9a2 2 0 0 1 2 -2z M8 21h8M12 17v4',
  P: 'M4 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0z M16 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0z M10 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0z M8 6h8M7.5 7.5 11 16M16.5 7.5 13 16',
  L: 'M4 5h6v5H4zM14 14h6v5h-6zM14 3h6v5h-6zM10 7h2v9h2',
  DB: 'M5 5a7 3 0 1 0 14 0a7 3 0 1 0 -14 0z M5 5v7c0 1.7 3.1 3 7 3s7-1.3 7-3V5M5 12v7c0 1.7 3.1 3 7 3s7-1.3 7-3v-7',
}

const designDocType = (docType?: string | null) => (docType ? docType.trim().toUpperCase() : '')

/** i18n key of the name a Node card shows for its kind (and document type). */
export function flowNodeKindLabelKey(kind: string, docType?: string | null): string {
  const key = flowNodeKindDisplay(kind).key
  if (isBugRoot(key, docType)) return BUG_LABEL_KEY
  const designLabel = key === 'design' ? DESIGN_DOC_TYPE_LABELS[designDocType(docType)] : undefined
  return designLabel ? `gui.designer.palette.items.${designLabel}` : `gui.designer.center.node_kinds.${key}`
}

export interface FlowNodeKindView extends FlowNodeKindDisplay {
  /** i18n key of the kind name. */
  labelKey: string
}

/**
 * (B4) — the one kind display of a Node (kind, document type): name key, glyph and accent.
 * The Canvas card head and the Inspector header both take it, so a Requirement switched to a Bug shows the same kind
 * in both. The card's own title is not part of it.
 */
export function flowNodeKindView(kind: string, docType?: string | null): FlowNodeKindView {
  return { ...flowNodeKindDisplay(kind, docType), labelKey: flowNodeKindLabelKey(kind, docType) }
}

/**
 * The join card (node type `join`): two lines meeting into one, with its own color and name. It is no work card kind,
 * so it stays out of FLOW_NODE_KINDS. The Canvas card and the Inspector header both take this one display.
 */
export const JOIN_KIND_VIEW = {
  key: 'join',
  icon: 'M4 5c5 0 6 7 11 7h5 M4 19c5 0 6-7 11-7 M17 9l3 3-3 3',
  accent: '#2dd4bf',
  labelKey: 'gui.designer.lines.join_card',
} as const

/** null when the Node has no state or an unknown state key (the state is then omitted). */
export function flowNodeStateDisplay(state: string | null | undefined): FlowNodeStateDisplay | null {
  if (!state || !isKnown(FLOW_NODE_STATES, state)) return null
  return { key: state, tone: STATE_TONES[state] }
}

/** 0148: only an initial wait is unmarked. Unknown warning/danger states always retain a glyph. */
export const NO_ICON_KEYS: readonly string[] = ['draft', 'pending']
export const HEADER_GLYPHS = {
  clock: 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z M12 7v5l3 2',
  canceled: 'M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z M8 8l8 8 M16 8l-8 8',
  check: 'M5 12l4 4L19 6',
  /** approved after the review count ran out - the check with an exclamation mark beside it. */
  checkAlert: 'M3 12.5l4 4L15 8 M20 5v8 M20 17.5h.01',
  error: 'M4 4l16 16 M20 4L4 20 M12 2a10 10 0 1 0 0 20a10 10 0 0 0 0-20',
  warning: 'M8 3h8l5 5v8l-5 5H8l-5-5V8z M12 7v6 M12 17h.01',
  intervention: 'M12 3L2 21h20L12 3z M12 9v5 M12 17h.01',
  rejected: 'M9 5l-6 6 6 6 M3 11h10a7 7 0 0 1 7 7v2',
  revised: 'M4 16v4h4L20 8l-4-4L4 16z M13 7l4 4',
  hand: FLOW_NODE_HOLD_ICON,
  conflict: 'M6 3v5l12 8v5 M18 3v5L6 16v5 M3 3h6 M15 3h6',
} as const
export const HEADER_ICON_KEYS: Readonly<Record<string, keyof typeof HEADER_GLYPHS>> = {
  instruction_write_wait: 'clock', result_write_wait: 'clock', waiting: 'clock', manual_write_wait: 'clock',
  ai_setup_required: 'warning', ai_unavailable: 'error', no_result: 'error', incomplete: 'error',
  waiting_answer: 'clock', answering_ai: 'clock', waiting_human_answer: 'clock', waiting_writer: 'clock', writing_instruction: 'clock', writing_result: 'clock',
  working: 'clock', needs_intervention: 'intervention', system_error: 'error', approved: 'check',
  rejected: 'rejected', revised: 'revised', closed: 'clock', waiting_confirm: 'hand', publishing: 'clock',
  conflict_review: 'conflict', recovery_required: 'error', confirmed: 'check', canceled: 'canceled',
  in_progress: 'clock', review: 'clock', done: 'check', blocked: 'error',
}
export function flowNodeHeaderIcon(state: { key: string; tone: FlowNodeStateTone } | null | undefined) {
  if (!state) return null
  if (NO_ICON_KEYS.includes(state.key) && !['warning', 'danger'].includes(state.tone)) return null
  const glyph = state.key === 'approved' && state.tone === 'warning' ? 'checkAlert'
    : HEADER_ICON_KEYS[state.key] ?? (state.tone === 'danger' ? 'error' : state.tone === 'warning' ? 'warning' : state.tone === 'success' ? 'check' : 'clock')
  const tone: FlowNodeStateTone = glyph === 'error' ? 'danger' : state.key === 'revised' ? 'info'
    : ['working', 'writing_instruction', 'writing_result', 'in_progress', 'publishing', 'rejected'].includes(state.key) ? 'warning' : state.tone
  return { path: HEADER_GLYPHS[glyph], tone }
}
