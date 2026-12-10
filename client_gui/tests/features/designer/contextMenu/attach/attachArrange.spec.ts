/**
 * Alignment · layout (blank Canvas) and alignment (multi-selected card) of the attached Designer context menu: the Edit
 * menu's alignment / layout through the Center session, with the same rule, one arrangeNodes and one undo.
 */
import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { DESIGNER_ARRANGE_GROUPS, isMenuCommandEnabled } from '@/features/designer/top/designerTop'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { settle } from '@testkit/time/settle'
import { card, graphOf, mountHarness, pane, watchCalls } from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import {
  closeWithEscape, hover, item, itemTexts, items, menuEl, rightClick,
} from '@testkit/seed/features/designer/contextMenu/menuDom'

const ORDER = DESIGNER_ARRANGE_GROUPS.flat()
const words = (command: string) => i18n.global.t(`gui.designer.top.arrange.${command.slice(5)}`)
async function openSub(target: Element, parent: string) {
  rightClick(target)
  await settle(2)
  hover(item(parent))
  await settle(2)
}
/** What the Edit menu rule says for each alignment / layout command right now. */
const rule = (center: DesignerCenterSession) => ORDER.map((command) => [command, !isMenuCommandEnabled(command, 'idle', {
  project: true, group: false, flow: center.state.activeFlowId !== null, selectedCount: center.state.views.f1.selectedNodeIds.length,
})])
const positions = (center: DesignerCenterSession) =>
  // By card id: an undone move may put the cards back in another array order.
  graphOf(center).nodes.map((node) => [node.id, node.x, node.y]).sort((x, y) => String(x[0]).localeCompare(String(y[0])))

describe('Designer context menu: alignment through the Edit menu alignment submenu', () => {
  it('the blank Canvas submenu: the 8 commands in group order, 2 separators, the Edit menu words and rule', async () => {
    const { w, center } = await mountHarness()
    for (const selection of [['gn_a', 'gn_b'], ['gn_a', 'gn_b', 'gn_c']]) {
      center.setSelectMode(true)
      center.selectNodes('f1', selection)
      await settle(2)
      await openSub(pane(w), 'canvas.arrange')
      expect(items(1).map((entry) => entry.dataset.key)).toEqual(ORDER.map((command) => `canvas.arrange:${command}`))
      expect(itemTexts(1).map((text) => text.trim())).toEqual(ORDER.map((command) => words(command)))
      expect(document.querySelectorAll('[data-designer-context-menu] [data-level="1"] [role="separator"]')).toHaveLength(2)
      expect(items(1).map((entry, i) => [ORDER[i], entry.getAttribute('aria-disabled') === 'true'])).toEqual(rule(center))
      await closeWithEscape()
    }
    // 3 cards: every command on (2 cards: equal distribution off, checked against the same rule above).
    expect(rule(center).filter(([, off]) => off)).toEqual([])
  })

  it('fewer than 2 selected cards: alignment is disabled and its submenu does not open', async () => {
    const { w, center, calls } = await mountHarness()
    for (const selection of [[], ['gn_a']]) {
      center.selectNodes('f1', selection)
      await settle(2)
      await openSub(pane(w), 'canvas.arrange')
      expect(item('canvas.arrange').getAttribute('aria-disabled')).toBe('true')
      item('canvas.arrange').click()
      await settle(2)
      expect(document.querySelector('[data-designer-context-menu] [data-level="1"]')).toBeNull()
      await closeWithEscape()
    }
    expect(calls.arrange).toEqual([])
  })

  it('a chosen command runs arrangeNodes once on the selection, as one undo; selection and select mode stay', async () => {
    const { w, center, calls } = await mountHarness()
    center.setSelectMode(true)
    center.selectNodes('f1', ['gn_a', 'gn_lock'])
    await settle(2)
    const watched = watchCalls(center, ['arrangeNodes'])
    const before = positions(center)
    await openSub(pane(w), 'canvas.arrange')
    item('canvas.arrange:edit.align-top', 1).click()
    await settle(2)
    expect(menuEl()).toBeNull()
    expect(calls.arrange).toEqual([['f1', 'edit.align-top']])
    expect(watched.arrangeNodes).toEqual([['f1', 'align-top']])
    expect(positions(center)).toEqual([['gn_a', 0, 0], ['gn_b', 300, 0], ['gn_c', 600, 0], ['gn_lock', 0, 0]])
    expect(center.state.views.f1.selectedNodeIds).toEqual(['gn_a', 'gn_lock'])
    expect(center.selectMode.value).toBe(true)
    expect(center.undoEdit('f1')).toBe(true)
    expect(positions(center)).toEqual(before)
    expect(center.state.edits.f1?.canUndo ?? false).toBe(false)
  })

  it('alignment of a multi-selected card: the Edit menu commands on that selection; a selection change after opening runs nothing', async () => {
    const { w, center, calls } = await mountHarness()
    center.setSelectMode(true)
    center.selectNodes('f1', ['gn_a', 'gn_b', 'gn_c'])
    await settle(2)
    const watched = watchCalls(center, ['arrangeNodes'])
    await openSub(card(w, 'gn_b'), 'multi.arrange')
    expect(items(1).map((entry) => entry.dataset.key)).toEqual(ORDER.map((command) => `multi.arrange:${command}`))
    expect(items(1).every((entry) => entry.getAttribute('aria-disabled') === 'false')).toBe(true)
    const stale = item('multi.arrange:edit.distribute-horizontal', 1)
    center.selectNodes('f1', ['gn_a', 'gn_b'])
    await settle(2)
    expect(menuEl()).toBeNull()
    stale.click()
    await settle(2)
    expect(watched.arrangeNodes).toEqual([])
    expect(calls.arrange).toEqual([])

    // 2 selected: equal distribution waits for 3 (the Edit menu rule); disabled, it requests nothing.
    await openSub(card(w, 'gn_b'), 'multi.arrange')
    expect(items(1).filter((entry) => entry.getAttribute('aria-disabled') === 'true').map((entry) => entry.dataset.key))
      .toEqual(['multi.arrange:edit.distribute-horizontal', 'multi.arrange:edit.distribute-vertical'])
    item('multi.arrange:edit.distribute-horizontal', 1).click()
    await settle(2)
    expect(watched.arrangeNodes).toEqual([])
    item('multi.arrange:edit.align-right', 1).click()
    await settle(2)
    expect(watched.arrangeNodes).toEqual([['f1', 'align-right']])
    expect(graphOf(center).nodes.filter((node) => ['gn_a', 'gn_b'].includes(node.id)).map((node) => node.x)).toEqual([300, 300])
    expect(center.state.views.f1.selectedNodeIds).toEqual(['gn_a', 'gn_b'])
    expect(center.selectMode.value).toBe(true)
  })

  it('a not active Flow\'s menu never arranges: switching the Flow closes it', async () => {
    const { w, center, calls } = await mountHarness({ flows: ['f1', 'f2'] })
    center.activateFlow('f1')
    await settle(2)
    center.setSelectMode(true)
    center.selectNodes('f1', ['gn_a', 'gn_b'])
    await settle(2)
    await openSub(pane(w), 'canvas.arrange')
    const stale = item('canvas.arrange:edit.align-left', 1)
    center.activateFlow('f2')
    await settle(2)
    expect(menuEl()).toBeNull()
    stale.click()
    await settle(2)
    expect(calls.arrange).toEqual([])
  })
})
