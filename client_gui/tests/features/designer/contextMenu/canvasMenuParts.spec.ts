import { describe, expect, it } from 'vitest'
import { CARD_RUN_COMMANDS, COMMANDS, type MenuItem, type MenuTarget } from '@/features/designer/contextMenu/types'
import { canvasMenu } from '@/features/designer/contextMenu/canvasMenu'
import {
  actions, arrangeChoices, arrangeGroups, connectedNow, definitions, firstConnected, modelFor, targets,
} from '@testkit/seed/features/designer/contextMenu/menuFixtures'

const outline = (items: readonly MenuItem[]) => items.map((item) =>
  item.kind === 'separator' ? '|' : item.kind === 'submenu' ? item.children.map((child) => child.kind === 'separator' ? '|' : child.key) : item.key)

// The card's existing run menu carried into the single card menu only.
describe('card run items in the card menu', () => {
  const runItems = [
    { command: 'node.run.holdSet' as const, label: 'Hold 설정', disabled: false, danger: false },
    { command: 'node.run.timeMachine' as const, label: '되돌리기 — 완료', disabled: true, danger: true },
  ]
  const connected = [...firstConnected, ...CARD_RUN_COMMANDS]
  const available = { editable: true, structureEditable: true, definitionExists: true }
  it('keeps the 38 mockup commands apart from the three run commands', () => {
    expect(COMMANDS).toHaveLength(38)
    expect(CARD_RUN_COMMANDS.filter((command) => (COMMANDS as readonly string[]).includes(command))).toEqual([])
  })
  it('places run items before the final delete action on a single card, worded by the caller', () => {
    const single = canvasMenu({ target: targets[7] as never, available, connected, runItems })
    expect(single.items.map((item) => item.kind === 'separator' ? '|' : item.key))
      .toEqual(['node.detail', '|', 'node.copy', '|', 'node.run.holdSet', 'node.run.timeMachine', '|', 'node.delete'])
    expect(actions(single.items).map((item) => [item.label ?? null, item.disabled, item.danger])).toEqual([
      [null, true, false], [null, true, false], ['Hold 설정', false, false], ['되돌리기 — 완료', true, true], [null, false, true],
    ])
    expect(single.request('node.run.holdSet')).toEqual({ command: 'node.run.holdSet', target: targets[7] })
    expect(single.request('node.run.timeMachine')).toBeNull()
  })
  it('never adds them to a card of a multi-selection: its menu is the multi-selection one, no single card command', () => {
    const multi = canvasMenu({ target: targets[8] as never, available, connected: [...connected, ...connectedNow], runItems, arrange: arrangeChoices() })
    expect(outline(multi.items)).toEqual(['multi.editSettings', '|', 'multi.copy',
      ['multi.arrange:edit.align-left', 'multi.arrange:edit.align-center', 'multi.arrange:edit.align-right', '|',
        'multi.arrange:edit.align-top', 'multi.arrange:edit.align-middle', 'multi.arrange:edit.align-bottom', '|',
        'multi.arrange:edit.distribute-horizontal', 'multi.arrange:edit.distribute-vertical'], '|', 'multi.delete'])
    expect(actions(multi.items).some((item) => item.command.startsWith('node.'))).toBe(false)
    expect(multi.request('node.run.holdSet')).toBeNull()
    expect(multi.request('node.run.timeMachine')).toBeNull()
    expect(multi.request('node.delete')).toBeNull()
  })
  it('never adds them to the blank Canvas or a line, nor shows them unless connected', () => {
    for (const target of [targets[6], targets[9]]) {
      const model = canvasMenu({ target: target as never, available: { ...available, canSelectAll: true, graphReady: true, hasSaveTarget: true }, connected, runItems, definitions })
      expect(actions(model.items).some((item) => item.command.startsWith('node.run.'))).toBe(false)
    }
    const disconnected = canvasMenu({ target: targets[7] as never, available, connected: firstConnected, runItems })
    // The collapsed separator has no user-visible identity; the action grouping must remain intact.
    expect(outline(disconnected.items)).toEqual(['node.detail', '|', 'node.copy', '|', 'node.delete'])
    expect(disconnected.request('node.run.holdSet')).toBeNull()
    expect(disconnected.request('node.run.timeMachine')).toBeNull()
  })
})

describe('a discarded card in the card menu', () => {
  const remove = (available: object) => actions(canvasMenu({ target: targets[7] as never, available: available as never, connected: firstConnected }).items)
    .find((item) => item.command === 'node.delete')!
  const locked = { editable: false, structureEditable: true, definitionExists: true }

  it('follows the delete its card menu judged, also while the run locks the Canvas', () => {
    expect(remove(locked).disabled).toBe(true)
    expect(remove({ ...locked, discardedDelete: { disabled: false, linksFirst: false } })).toMatchObject({ disabled: false })
    expect(remove({ ...locked, editable: true, discardedDelete: { disabled: true, linksFirst: false } })).toMatchObject({ disabled: true })
  })

  it('shows the line that its arrows come first only when that is why', () => {
    expect(remove({ ...locked, discardedDelete: { disabled: true, linksFirst: true } })).toMatchObject({ disabled: true, hint: { key: 'linksFirst' } })
    expect(remove({ ...locked, discardedDelete: { disabled: true, linksFirst: false } }).hint).toBeUndefined()
  })
})

// Alignment · layout / alignment open the Edit menu's alignment / layout commands.
describe('alignment menus follow the Edit menu alignment submenu', () => {
  const canvas = targets[6]
  const multi = targets[8]
  const build = (target: MenuTarget, disabled?: (command: string) => boolean) =>
    canvasMenu({ target: target as never, connected: connectedNow, definitions, arrange: arrangeChoices(disabled),
      available: { editable: true, hasSaveTarget: true, canSelectAll: true, graphReady: true } })
  const sub = (target: MenuTarget, disabled?: (command: string) => boolean) =>
    build(target, disabled).items.find((item) => item.kind === 'submenu' && item.key.endsWith('.arrange'))!
  it.each([['canvas', canvas, 'canvas.arrange', 'arrangeLayout'], ['multi', multi, 'multi.arrange', 'arrange']] as const)(
    '%s: the arrow and the 8 commands in group order, a separator between groups, the words given', (_kind, target, command, labelKey) => {
      const parent = sub(target)
      expect(parent).toMatchObject({ kind: 'submenu', key: command, labelKey, icon: '≡', disabled: false })
      if (parent.kind !== 'submenu') throw new Error('not a submenu')
      expect(parent.children.map((child) => child.kind === 'separator' ? '|' : child.label)).toEqual([
        'align-left', 'align-center', 'align-right', '|', 'align-top', 'align-middle', 'align-bottom', '|',
        'distribute-horizontal', 'distribute-vertical',
      ])
      const model = build(target)
      for (const group of arrangeGroups) {
        for (const kind of group) expect(model.request(`${command}:${kind}`)).toEqual({ command, target, arrange: kind })
      }
      expect(model.request(command)).toBeNull()
    })
  it('takes each enabled state from the caller (the Edit menu rule): 2 cards -> align only, fewer -> parent disabled', () => {
    const two = (c: string) => c.startsWith('edit.distribute-')
    for (const target of [canvas, multi]) {
      const parent = sub(target, two)
      expect(parent.disabled).toBe(false)
      expect(actions([parent]).filter((child) => child.disabled).map((child) => child.arrange)).toEqual(['edit.distribute-horizontal', 'edit.distribute-vertical'])
      expect(build(target, two).request(`${target.kind}.arrange:edit.distribute-vertical`)).toBeNull()
      expect(sub(target, () => true).disabled).toBe(true)
      expect(build(target, () => true).request(`${target.kind}.arrange:edit.align-left`)).toBeNull()
    }
  })
  it('without the groups keeps the mockup single item; not connected it is unimplemented', () => {
    const plain = canvasMenu({ target: canvas as never, connected: connectedNow, available: { editable: true } })
    expect(actions(plain.items).find((item) => item.command === 'canvas.arrange')).toMatchObject({ kind: 'action', key: 'canvas.arrange', icon: '≡' })
    const unconnected = canvasMenu({ target: canvas as never, connected: firstConnected, arrange: arrangeChoices(), available: { editable: true } })
    const parent = unconnected.items.find((item) => item.key === 'canvas.arrange')!
    expect(parent).toMatchObject({ kind: 'submenu', disabled: false })
    expect(actions([parent]).every((child) => child.disabled && child.disabledReason === 'unimplemented')).toBe(true)
    expect(unconnected.request('canvas.arrange:edit.align-left')).toBeNull()
  })
  it('a single card and a line have no alignment (the mockup has none there)', () => {
    for (const target of [targets[7], targets[9]]) {
      const model = canvasMenu({ target: target as never, connected: connectedNow, arrange: arrangeChoices(),
        available: { editable: true, structureEditable: true, definitionExists: true } })
      expect(actions(model.items).some((item) => item.command.endsWith('.arrange'))).toBe(false)
    }
  })
})

// An orphan empty document card turns Delete on; any other card keeps its rule.
describe('orphan empty document card delete', () => {
  const deleteOf = (available: object) =>
    actions(canvasMenu({ target: targets[7] as never, available: available as never, connected: firstConnected }).items)
      .find((item) => item.command === 'node.delete')!
  it('is on for an orphan empty document card although it has no definition and its Flow draft is not editable', () => {
    expect(deleteOf({ editable: false, structureEditable: false, definitionExists: false, orphanDeletable: true }).disabled).toBe(false)
  })
  it('keeps the old rule for every other card', () => {
    expect(deleteOf({ editable: false, structureEditable: false, definitionExists: false }).disabled).toBe(true)
    expect(deleteOf({ editable: true, structureEditable: true, definitionExists: false, orphanDeletable: false }).disabled).toBe(true)
    expect(deleteOf({ editable: true, structureEditable: true, definitionExists: true }).disabled).toBe(false)
  })
})

// The Git parent follows the Git state read, not its children being awaiting integration / unimplemented.
describe('Git parent of the file and folder menu', () => {
  it('linked: the parent opens even though every child is planned or unimplemented', () => {
    for (const target of [targets[3], targets[4]]) {
      const parent = modelFor(target, connectedNow).items.find((item) => item.kind === 'submenu')!
      expect(parent).toMatchObject({ disabled: false })
      expect(actions([parent]).every((child) => child.disabled)).toBe(true)
    }
  })
  it.each(['unlinked', 'unavailable', 'no-worktree', 'denied'])('Git %s: the parent is disabled with that reason', (git) => {
    for (const target of [targets[3], targets[4]]) {
      const parent = modelFor(target, connectedNow, { git }).items.find((item) => item.kind === 'submenu')!
      expect(parent).toMatchObject({ disabled: true, disabledReason: git })
    }
  })
})
