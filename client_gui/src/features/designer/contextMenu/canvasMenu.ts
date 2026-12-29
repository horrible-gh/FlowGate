// ④ canvas menu: blank canvas / single card / multi-selected card / edge
//The card kind is decided from selectedNodeIds membership alone (same
// in move and select mode) and never changes the selection. The add-card submenu lists the supplied
// built-in palette definitions (custom items excluded); the blank-canvas snapshot carries the
// canvas coordinate the card is added at.
// a single card also lists the card's existing run menu items (Set / release Hold,
// Rewind) the caller judged and worded, after a separator. A card of a multi-selection never takes them (§3.6).
// a single card also has Copy ID (node.copyId, outside the mockup's 40: hidden where not connected).
// alignment · layout (blank Canvas) and alignment (multi-selected card) open the Edit menu's
// alignment / layout commands as a submenu — the groups, order, words and enabled state the caller gives (the top menu's
// DESIGNER_ARRANGE_GROUPS and isMenuCommandEnabled); a separator between groups. Without them the item keeps the
// mockup's single entry. The › and the submenu are the one structural difference from the mockup.

import { action as a, makeMenu, separator as s, snapshot, submenu } from './model'
import type { CanvasTarget, CardDefinition, CardRunCommand, MenuAction, MenuItem, MenuSeparator, PartInput } from './types'
export interface CanvasAvailability {
  readonly editable: boolean
  readonly hasSaveTarget?: boolean
  readonly canSelectAll?: boolean
  readonly graphReady?: boolean
  readonly structureEditable?: boolean
  readonly definitionExists?: boolean
  /** the card is an orphan empty document card whose Delete is on (the server's document delete). */
  readonly orphanDeletable?: boolean
  /** a discarded card's Delete as its card menu judged it; `linksFirst`: several cards on both sides, its arrows come first. */
  readonly discardedDelete?: { readonly disabled: boolean; readonly linksFirst: boolean }
  readonly progressed?: boolean
  /**
   * the card has an id to copy — its card number (the full display id), else a
   * bound document (its id); without either the ID Copy item is disabled.
   */
  readonly hasCardId?: boolean
  /**
   * the arrow is a branch arrow (its source card has two or more arrows out) — `available` to continue the
   * original line, already the `current` one, or `unsaved` (not stored yet); absent / null: no such item.
   */
  readonly continueLine?: 'available' | 'current' | 'unsaved' | null
  /** the lines may be changed now (no run lock, not read only). */
  readonly lineEditable?: boolean
  /** copied cards can be pasted on this Flow now (the Flow copied from). */
  readonly canPaste?: boolean
  /** the card is a subflow: its menu is Rename and Remove alone. */
  readonly subflow?: { readonly rename: boolean; readonly remove: boolean }
  /** the cards are inside a subflow: whether they may go out to the main Canvas now; absent on the main Canvas. */
  readonly takeOut?: boolean
  /** the Flow is not read only (a multi-selection's settings, Hold and Discard go card by card). */
  readonly writable?: boolean
}
/** One item of the card's existing run menu, already judged (disabled) and worded (label) by the caller. */
export interface CardRunItem {
  readonly command: CardRunCommand
  readonly label: string
  readonly disabled: boolean
  readonly danger: boolean
  /** Why it is off, as a small line under the label (else the label tells it). */
  readonly hint?: string
}
/** One Edit › alignment / layout command, worded and judged (its top menu rule) by the caller. */
export interface ArrangeChoice {
  readonly command: string
  readonly label: string
  readonly disabled: boolean
}
export interface CanvasMenuInput extends PartInput<CanvasTarget, CanvasAvailability> {
  readonly definitions?: readonly CardDefinition[]
  readonly runItems?: readonly CardRunItem[]
  /** The alignment / layout submenu, one group per separator (blank Canvas and multi-selected card). */
  readonly arrange?: readonly (readonly ArrangeChoice[])[]
}
const RUN_ICONS: Readonly<Record<CardRunCommand, string>> = { 'node.run.switchToBug': '⇄', 'node.run.switchToRequirement': '⇄', 'node.run.holdSet': '⏸', 'node.run.holdRelease': '▶', 'node.run.timeMachine': '↺', 'node.run.discard': '⊘', 'node.run.discardCancel': '↩' }
function arrangeItem(command: 'canvas.arrange' | 'multi.arrange', labelKey: string, groups: readonly (readonly ArrangeChoice[])[]): MenuItem {
  const choices = groups.filter((group) => group.length)
  if (!choices.length) return a(command, labelKey, '≡')
  const children: (MenuAction | MenuSeparator)[] = choices.flatMap((group, index) => [
    ...(index ? [s(`${command}:group-${index}`)] : []),
    ...group.map((choice) => ({ ...a(command, '', '', choice.disabled), key: `${command}:${choice.command}`, label: choice.label, arrange: choice.command })),
  ])
  return submenu(command, labelKey, '≡', children)
}
/** Selection mode is deliberately not an input: membership alone determines the kind. */
export function canvasNodeTarget(flowId: string, nodeId: string, selectedNodeIds: readonly string[]): CanvasTarget {
  return snapshot(selectedNodeIds.length >= 2 && selectedNodeIds.includes(nodeId)
    ? { kind: 'multi', flowId, nodeId, selectedNodeIds }
    : { kind: 'node', flowId, nodeId })
}
export function canvasMenu({ target, available: v, connected, definitions = [], runItems = [], arrange = [] }: CanvasMenuInput) {
  let items: MenuItem[]
  if (target.kind === 'canvas') {
    const cards = definitions.filter((definition) => !definition.custom).map((definition) => ({
      ...a('canvas.addCard', 'addCard', '＋', !v.editable || !v.hasSaveTarget),
      key: `canvas.addCard:${definition.itemId}`, label: definition.label, definition,
    }))
    items = [
      submenu('canvas.addCard', 'addCard', '＋', cards), s('canvas-paste'),
      a('canvas.paste', 'paste', '▣', !v.editable || !v.canPaste), a('canvas.selectAll', 'selectAll', '▢', !v.canSelectAll || !v.graphReady),
      s('canvas-arrange'), arrangeItem('canvas.arrange', 'arrangeLayout', arrange),
    ]
  } else if (target.kind === 'node' && v.subflow) {
    items = [a('subflow.rename', 'rename', '✎', !v.subflow.rename), s('subflow-remove'), a('subflow.remove', 'remove', '×', !v.subflow.remove, true)]
  } else if (target.kind === 'node') {
    items = [a('node.detail', 'detail', 'ⓘ'), s('node-copy'), a('node.copy', 'copy', '▣'), a('node.copyId', 'copyId', '#', !v.hasCardId), ...(runItems.length ? [s('node-run'), ...runItems.map((item) => ({
        ...a(item.command, '', RUN_ICONS[item.command], item.disabled, item.danger), label: item.label, ...(item.hint ? { hint: { text: item.hint } } : {}),
      }))] : []), s('node-delete'), ...(v.takeOut === undefined ? [] : [a('node.takeOut', 'takeOut', '↗', !v.takeOut)]),
      { ...a('node.delete', v.takeOut === undefined ? 'delete' : 'remove', '×', !v.orphanDeletable && (v.discardedDelete?.disabled ?? (!v.editable || !v.structureEditable || !v.definitionExists)), true),
        ...(v.discardedDelete?.linksFirst ? { hint: { key: 'linksFirst' } } : {}) }]
  } else if (target.kind === 'multi') {
    // Hold Settings / Hold Release / Discard… on every card of the selection (each card's own rule decides).
    items = [a('multi.editSettings', 'editSettings', '⚙', !v.writable), s('multi-copy'), a('multi.copy', 'copy', '▣'),
      arrangeItem('multi.arrange', 'arrange', arrange), s('multi-run'),
      a('multi.holdSet', 'holdSet', RUN_ICONS['node.run.holdSet'], !v.writable), a('multi.holdRelease', 'holdRelease', RUN_ICONS['node.run.holdRelease'], !v.writable),
      a('multi.discard', 'discard', RUN_ICONS['node.run.discard'], !v.writable, true),
      s('multi-delete'), ...(v.takeOut === undefined ? [] : [a('multi.takeOut', 'takeOut', '↗', !v.takeOut)]),
      a('multi.delete', v.takeOut === undefined ? 'delete' : 'remove', '×', !v.editable, true)]
  } else {
    // a branch arrow also offers "continue the original line" (which arrow keeps the source card's line).
    items = [
      ...(v.continueLine ? [a('edge.continueLine', 'continueLine', '⤳', v.continueLine !== 'available' || !v.lineEditable), s('edge-line')] : []),
      a('edge.disconnect', 'disconnect', '⌁', !v.editable || !!v.progressed, true),
    ]
  }
  return makeMenu(target, items, connected)
}

