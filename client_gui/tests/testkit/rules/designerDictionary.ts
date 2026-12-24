import { listDifference, readSource } from '@testkit/rules/folderRules'
import type { Tree } from '@testkit/rules/dictionaryRules'

// What the designer blocks of the dictionaries must hold, compared with the model constants of the designer parts.
// Each function answers a list of lines, one per violation; an empty list means the rule holds.

/** The keys of a branch, compared as sets (order does not matter). */
const sameKeys = (label: string, branch: unknown, expected: readonly string[]): string[] =>
  listDifference(Object.keys((branch ?? {}) as object), expected).map((line) => `${label}: ${line}`)

/** The keys of a branch, compared in the order the model lists them. */
function sameKeyOrder(label: string, branch: unknown, expected: readonly string[]): string[] {
  const actual = Object.keys((branch ?? {}) as object)
  return JSON.stringify(actual) === JSON.stringify(expected) ? [] : [`${label}: keys are [${actual.join(', ')}], expected [${expected.join(', ')}]`]
}

const absent = (label: string, branch: unknown, names: readonly string[]): string[] =>
  names.filter((name) => Object.prototype.hasOwnProperty.call(branch ?? {}, name)).map((name) => `${label}: must not have ${name}`)

/** The dictionary file of a language has one top-level `designer` block, and it holds exactly these blocks. */
export function designerBlockViolations(srcRoot: string, locale: string, messages: Tree, blocks: readonly string[]): string[] {
  const count = (readSource(srcRoot, `app/i18n/${locale}.ts`).match(/^ {2}designer:\s*\{/gm) ?? []).length
  return [...(count === 1 ? [] : [`${locale}.ts: ${count} top-level designer blocks, expected 1`]), ...sameKeys('designer', messages.designer, blocks)]
}

export const CENTER_KEYS = [
  'tabs_label', 'close_tab', 'graph_loading', 'graph_load_failed', 'retry', 'canvas_label', 'node_kinds', 'node_states',
  'edge', 'card_states', 'approval', 'card_approval_reasons', 'subflow',
]

/** The center's node kind and state names match the node kind model. */
export function centerKindViolations(messages: Tree, kinds: readonly string[], states: readonly string[]): string[] {
  return [
    ...sameKeys('designer.center.node_kinds', messages.designer.center.node_kinds, [...kinds, 'unknown']),
    ...sameKeys('designer.center.node_states', messages.designer.center.node_states, states),
  ]
}

/** The center keys, and none of the removed ones (empty graph text, ownership badge, workspace placeholders, no-open-flow text). */
export function centerKeyViolations(messages: Tree): string[] {
  const center = messages.designer.center
  return [
    ...sameKeys('designer.center', center, CENTER_KEYS),
    ...absent('designer.center', center, ['empty_graph', 'ownership', 'no_open_flow', 'no_open_flow_desc']),
    ...sameKeys('designer.center.edge', center.edge, ['locked', 'remove']),
    ...absent('designer.shell', messages.designer.shell, ['workspace_label', 'workspace_parts', 'active_flow', 'no_active_flow']),
  ]
}

const strings = (value: unknown): string[] =>
  typeof value === 'string' ? [value] : value && typeof value === 'object' ? Object.values(value).flatMap(strings) : []

/** Korean center texts must not spell the term as Flow, as a Korean word for stream, or cut off, and Japanese ones must not write Flow. */
export function centerTermViolations(ko: Tree, ja: Tree): string[] {
  const out: string[] = []
  for (const text of strings(ko.designer.center)) if (/Flow|흐름|플로(?!우)/.test(text)) out.push(`ko: ${text}`)
  for (const text of strings(ja.designer.center)) if (/Flow/.test(text)) out.push(`ja: ${text}`)
  if (!String(ko.designer.center.tabs_label).includes('플로우')) out.push('ko: tabs_label has no 플로우')
  if (!String(ja.designer.center.tabs_label).includes('フロー')) out.push('ja: tabs_label has no フロー')
  return out
}

export interface PaletteModel {
  PALETTE_CATEGORIES: readonly string[]
  DEFAULT_PALETTE_ITEMS: readonly { labelKey: string }[]
  PALETTE_COLOR_CHOICES: readonly { key: string }[]
}

/** The palette blocks cover the categories, items, icons and colors of the palette model. */
export function paletteKeyViolations(messages: Tree, model: PaletteModel, icons: readonly string[]): string[] {
  const palette = messages.designer.palette
  return [
    ...sameKeys('palette.categories', palette.categories, model.PALETTE_CATEGORIES),
    ...sameKeys('palette.items', palette.items, model.DEFAULT_PALETTE_ITEMS.map((item) => item.labelKey)),
    ...sameKeys('palette.icons', palette.icons, icons),
    ...sameKeys('palette.colors', palette.colors, model.PALETTE_COLOR_CHOICES.map((choice) => choice.key)),
  ]
}

/** The inspector blocks list the tab model's tabs and exactly the keys the frame and its parts read. */
export function inspectorKeyViolations(messages: Tree, tabs: readonly string[]): string[] {
  const inspector = messages.designer.inspector
  return [
    ...sameKeys('inspector', inspector, [
      'label', 'tabs', 'tabs_label', 'doc_status_label', 'run_status_label', 'review_status', 'run_status', 'pane', 'header', 'slot', 'review',
      'origin', 'lock', 'run_settings', 'unconnected', 'slot_state', 'menu',
    ]),
    ...sameKeyOrder('inspector.tabs', inspector.tabs, tabs),
    ...sameKeys('inspector.review_status', inspector.review_status, ['approved', 'pending_review', 'rejected', 'revised', 'wf_done', 'wf_in_progress']),
    ...sameKeys('inspector.run_status', inspector.run_status, ['completed', 'done', 'failed', 'open', 'pending', 'rejected', 'review', 'running', 'stopped']),
    ...sameKeys('inspector.pane', inspector.pane, ['details', 'disabled', 'empty', 'error', 'loading', 'retry']),
    ...sameKeys('inspector.header', inspector.header, [
      'copied', 'copy_id', 'kind_bug', 'memo', 'memo_unavailable', 'more', 'read_only', 'read_only_conflict', 'read_only_revision', 'state_tip',
    ]),
    ...sameKeys('inspector.slot', inspector.slot, ['actions', 'author', 'blank', 'edit', 'history', 'history_count', 'history_detail', 'none', 'open', 'progress']),
    ...sameKeys('inspector.slot.actions', inspector.slot.actions, ['ai_invoke', 'ai_invoke_running', 'write']),
    ...sameKeyOrder('inspector.slot.author', inspector.slot.author, ['instruction_ai_or_human']),
    ...sameKeys('inspector.slot_state', inspector.slot_state, ['closed', 'in_progress', 'writing']),
    ...sameKeys('inspector.menu', inspector.menu, ['history']),
    ...sameKeys('inspector.run_settings', inspector.run_settings, [
      'advanced', 'ai_judge_mode', 'ai_judge_run_sec', 'ai_judge_runs', 'auto_case_timeout_sec', 'duration', 'failed', 'restart', 'review_ai', 'review_basis', 'review_count',
      'run_ai', 'scenario_title', 'time_limit_sec', 'title', 'verify_max_runs', 'verify_run_sec', 'writer_ai',
    ]),
    ...absent('designer.shell', messages.designer.shell, ['bottom_label', 'bottom_parts']),
    ...(messages.designer.shell.minimap_label === 'MINIMAP' ? [] : ['designer.shell.minimap_label is not MINIMAP']),
  ]
}

export interface TopModel {
  DESIGNER_SEARCH_SCOPES: readonly string[]
  DESIGNER_SEARCH_EXAMPLES: readonly string[]
  DESIGNER_DENSITIES: readonly string[]
  DESIGNER_ARRANGE_GROUPS: readonly (readonly string[])[]
  DESIGNER_MENUS: readonly { key: string; entries: readonly { kind: string; label?: string }[] }[]
}

/** The top band block covers every scope, example, density, menu and menu item, and every alignment command. */
export function topKeyViolations(messages: Tree, model: TopModel): string[] {
  const top = messages.designer.top
  const out = [
    ...sameKeyOrder('top.search.scopes', top.search.scopes, model.DESIGNER_SEARCH_SCOPES),
    ...sameKeyOrder('top.search.placeholders', top.search.placeholders, model.DESIGNER_SEARCH_SCOPES),
    ...sameKeyOrder('top.search.examples', top.search.examples, model.DESIGNER_SEARCH_EXAMPLES),
    ...sameKeyOrder('top.search.example_values', top.search.example_values, model.DESIGNER_SEARCH_EXAMPLES),
    ...sameKeyOrder('top.densities', top.densities, model.DESIGNER_DENSITIES),
    ...sameKeyOrder('top.menus', top.menus, model.DESIGNER_MENUS.map((menu) => menu.key)),
    ...sameKeyOrder('top.arrange', top.arrange, model.DESIGNER_ARRANGE_GROUPS.flat().map((command) => command.slice('edit.'.length))),
    ...absent('designer.shell', messages.designer.shell, ['top_label', 'top_parts']),
  ]
  for (const entry of model.DESIGNER_MENUS.flatMap((menu) => menu.entries)) {
    if (['command', 'recent', 'density', 'arrange'].includes(entry.kind) && !Object.prototype.hasOwnProperty.call(top.items ?? {}, entry.label ?? '')) {
      out.push(`top.items: no text for ${entry.label}`)
    }
  }
  return out
}

/** The run command block of the top band: the two run modes, and recovery texts that are filled and equal in every language. */
export function runCommandViolations(catalogs: Record<string, Tree>, recoveryKeys: number): string[] {
  const out: string[] = []
  const sets: string[][] = []
  for (const [locale, messages] of Object.entries(catalogs)) {
    const top = messages.designer.top
    out.push(...sameKeys(`${locale} top.run_command`, top.run_command, ['full', 'step']))
    if (!top.run_command?.step || !top.run_command?.full) out.push(`${locale}: a run mode label is empty`)
    if (!top.run_command_recovery) {
      out.push(`${locale}: no run_command_recovery`)
      continue
    }
    sets.push(Object.keys(top.run_command_recovery).sort())
    for (const [key, value] of Object.entries(top.run_command_recovery)) {
      if (typeof value !== 'string' || value.length === 0) out.push(`${locale} run_command_recovery.${key}: not a filled text`)
    }
  }
  if (sets[0] && sets[0].length !== recoveryKeys) out.push(`run_command_recovery has ${sets[0].length} keys, expected ${recoveryKeys}`)
  for (const set of sets.slice(1)) out.push(...listDifference(set, sets[0] ?? []).map((line) => `run_command_recovery ${line}`))
  return out
}
