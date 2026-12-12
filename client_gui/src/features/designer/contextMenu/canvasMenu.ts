// ④ canvas menu: blank canvas / single card / multi-selected card / edge
// (0006-D rev2 §3.6, §5.3 ④). The card kind is decided from selectedNodeIds membership alone (same
// in move and select mode) and never changes the selection. The add-card submenu lists the supplied
// built-in palette definitions (custom items excluded); the blank-canvas snapshot carries the
// canvas coordinate the card is added at.
// flowgate.v02.0060 T#2: a single card also lists the card's existing run menu items (0061 T#15 Hold 설정 / 해제,
// 되돌리기) the caller judged and worded, after a separator. A card of a multi-selection never takes them (§3.6).
// flowgate.v02gui.0003: a single card also has ID 복사 (node.copyId, outside the mockup's 40: hidden where not connected).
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
  /** F178-4: the card is an orphan empty document card whose 삭제 is on (the server's document delete). */
  readonly orphanDeletable?: boolean
  readonly progressed?: boolean
  /**
   * flowgate.v02gui.0003 / v02test.0077: the card has an id to copy — its card number (the full display id), else a
   * bound document (its id); without either the ID 복사 item is disabled.
   */
  readonly hasCardId?: boolean
  /**
   * F116-5: the arrow is a branch arrow (its source card has two or more arrows out) — `available` to continue the
   * original line, already the `current` one, or `unsaved` (not stored yet); absent / null: no such item.
   */
  readonly continueLine?: 'available' | 'current' | 'unsaved' | null
  /** F116-5: the lines may be changed now (no run lock, not read only). */
  readonly lineEditable?: boolean
  /** F154-7: copied cards can be pasted on this Flow now (the Flow copied from). */
  readonly canPaste?: boolean
  /** F154-7: the Flow is not read only (a multi-selection's settings, Hold and 폐기 go card by card). */
  readonly writable?: boolean
}
/** One item of the card's existing run menu, already judged (disabled) and worded (label) by the caller. */
export interface CardRunItem {
  readonly command: CardRunCommand
  readonly label: string
  readonly disabled: boolean
  readonly danger: boolean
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
const RUN_ICONS: Readonly<Record<CardRunCommand, string>> = { 'node.run.holdSet': '⏸', 'node.run.holdRelease': '▶', 'node.run.timeMachine': '↺', 'node.run.discard': '⊘', 'node.run.discardCancel': '↩' }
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
  } else if (target.kind === 'node') {
    items = [a('node.detail', 'detail', 'ⓘ'), s('node-copy'), a('node.copy', 'copy', '▣'), a('node.copyId', 'copyId', '#', !v.hasCardId), ...(runItems.length ? [s('node-run'), ...runItems.map((item) => ({
        ...a(item.command, '', RUN_ICONS[item.command], item.disabled, item.danger), label: item.label,
      }))] : []), s('node-delete'),
      a('node.delete', 'delete', '×', !v.orphanDeletable && (!v.editable || !v.structureEditable || !v.definitionExists), true)]
  } else if (target.kind === 'multi') {
    // F154-7: Hold 설정 / Hold 해제 / 폐기… on every card of the selection (each card's own rule decides).
    items = [a('multi.editSettings', 'editSettings', '⚙', !v.writable), s('multi-copy'), a('multi.copy', 'copy', '▣'),
      arrangeItem('multi.arrange', 'arrange', arrange), s('multi-run'),
      a('multi.holdSet', 'holdSet', RUN_ICONS['node.run.holdSet'], !v.writable), a('multi.holdRelease', 'holdRelease', RUN_ICONS['node.run.holdRelease'], !v.writable),
      a('multi.discard', 'discard', RUN_ICONS['node.run.discard'], !v.writable, true),
      s('multi-delete'), a('multi.delete', 'delete', '×', !v.editable, true)]
  } else {
    // F116-5: a branch arrow also offers "continue the original line" (which arrow keeps the source card's line).
    items = [
      ...(v.continueLine ? [a('edge.continueLine', 'continueLine', '⤳', v.continueLine !== 'available' || !v.lineEditable), s('edge-line')] : []),
      a('edge.disconnect', 'disconnect', '⌁', !v.editable || !!v.progressed, true),
    ]
  }
  return makeMenu(target, items, connected)
}

