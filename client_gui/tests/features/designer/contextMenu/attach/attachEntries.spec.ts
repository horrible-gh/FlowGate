/**
 * The Designer context menu attached: the project tree row against the tree, the Flow tabs, the Palette, and the items that
 * are awaiting integration or unimplemented, which never reach the session.
 */
import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { settle } from '@testkit/time/settle'
import {
  card, connector, graphOf, invariants, mountHarness, noCalls, pane, tabEl, watchCalls,
} from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import {
  closeWithEscape, disabledKeys, item, itemTexts, items, menuEl, press, rightClick,
} from '@testkit/seed/features/designer/contextMenu/menuDom'

describe('Designer context menu: project tree row against the tree', () => {
  it('new Flow runs only while the Explorer tree holds the Group: checked on open, while open and right before running', async () => {
    const { calls } = await mountHarness()
    const row = document.createElement('div')
    document.body.appendChild(row)
    const inTree = ref(true)
    const open = () => {
      let opened = false
      row.addEventListener('contextmenu', (event) => {
        opened = connector().api.project(event, { kind: 'group', projectId: 'p', groupId: 'module:p:ui' }, row, () => inTree.value)
      }, { once: true })
      rightClick(row)
      return opened
    }
    expect(open()).toBe(true)
    await settle(2)
    expect(items().map((entry) => [entry.dataset.key, entry.getAttribute('aria-disabled'), entry.title])).toEqual([['group.newFlow', 'false', ''], ['group.rename', 'true', '연결 예정']])
    // Gone from the tree and chosen in the same tick (before the open menu's check reacts): nothing runs.
    inTree.value = false
    item('group.newFlow').click()
    await settle(2)
    expect(menuEl()).toBeNull()
    expect(calls.flowCreate).toEqual([])

    // Gone while the menu is open: it closes; a stale item runs nothing.
    inTree.value = true
    expect(open()).toBe(true)
    await settle(2)
    const stale = item('group.newFlow')
    inTree.value = false
    await settle(2)
    expect(menuEl()).toBeNull()
    stale.click()
    await settle(2)
    expect(calls.flowCreate).toEqual([])

    // A row not in the tree opens no menu; with the Group there, new Flow runs on it.
    expect(open()).toBe(false)
    expect(menuEl()).toBeNull()
    inTree.value = true
    expect(open()).toBe(true)
    await settle(2)
    item('group.newFlow').click()
    await settle(2)
    expect(calls.flowCreate).toEqual([['p', 'module:p:ui']])
  })
})

describe('Designer context menu: Flow tabs', () => {
  it('close on an inactive tab closes that tab only and keeps the active one', async () => {
    const { w, center } = await mountHarness({ flows: ['f1', 'f2', 'f3'] })
    center.activateFlow('f1')
    await settle(2)
    rightClick(tabEl(w, 'f2'))
    await settle(2)
    expect(center.state.activeFlowId).toBe('f1')
    expect(itemTexts()).toEqual(['× 닫기', '⊟ 다른 탭 닫기', '☒ 전체 닫기'])
    item('tab.close').click()
    await settle(2)
    expect(center.state.tabs.map((tab) => tab.flowId)).toEqual(['f1', 'f3'])
    expect(center.state.activeFlowId).toBe('f1')
  })

  it('close others and close all close through the session one tab at a time', async () => {
    const { w, center } = await mountHarness({ flows: ['f1', 'f2', 'f3'] })
    const watched = watchCalls(center, ['closeFlow'])
    rightClick(tabEl(w, 'f2'))
    await settle(2)
    item('tab.closeOthers').click()
    await settle(2)
    expect(watched.closeFlow.map(([id]) => id)).toEqual(['f1', 'f3'])
    expect(center.state.tabs.map((tab) => tab.flowId)).toEqual(['f2'])
    rightClick(tabEl(w, 'f2'))
    await settle(2)
    expect(item('tab.closeOthers').getAttribute('aria-disabled')).toBe('true')
    item('tab.closeAll').click()
    await settle(2)
    expect(center.state.tabs).toEqual([])
    expect(center.state.activeFlowId).toBeNull()
  })

  it('the blank strip has close all only enabled; a closed target tab closes the menu', async () => {
    const { w, center } = await mountHarness({ flows: ['f1', 'f2'] })
    rightClick(w.get('[data-test="designer-flow-tabs"]').element)
    await settle(2)
    expect(disabledKeys()).toEqual([['tab.close', 'true'], ['tab.closeOthers', 'true'], ['tab.closeAll', 'false']])
    await closeWithEscape()
    rightClick(tabEl(w, 'f1'))
    await settle(2)
    center.closeFlow('f1')
    await settle(2)
    expect(menuEl()).toBeNull()
  })
})

describe('Designer context menu: Palette', () => {
  const paletteCard = (w: VueWrapper, id: string) => w.get(`[data-test="designer-palette-item"][data-item-id="${id}"]`).element

  it('add card selects the card for the Canvas click placement only when chosen', async () => {
    const { w, calls } = await mountHarness()
    rightClick(paletteCard(w, 'protocol'))
    await settle(2)
    expect(calls.palette).toEqual([])
    expect(itemTexts()).toEqual(['＋ 카드 추가'])
    item('palette.addCard').click()
    await settle(2)
    expect(calls.palette.map((picked) => picked.itemId)).toEqual(['protocol'])
  })

  it('cannot place on a not editable Canvas: the menu opens with add card disabled', async () => {
    const { w, calls } = await mountHarness({ editable: false })
    rightClick(paletteCard(w, 'task'))
    await settle(2)
    expect(item('palette.addCard').getAttribute('aria-disabled')).toBe('true')
    item('palette.addCard').click()
    await settle(2)
    expect(calls.palette).toEqual([])
  })

  // No target shows no menu at all; the browser's own menu is blocked too (a separate rule).
  it('the blank Palette is no target: no menu, no browser menu, an open menu closes', async () => {
    const { w } = await mountHarness()
    rightClick(pane(w))
    await settle(2)
    expect(menuEl()).not.toBeNull()
    const event = rightClick(w.get('[data-test="designer-palette"]').element)
    await settle(2)
    expect(event.defaultPrevented).toBe(true)
    expect(menuEl()).toBeNull()
  })
})

// The items awaiting integration or unimplemented never reach the session.
describe('Designer context menu: availability and implemented card commands', () => {
  it('paste without a clipboard is disabled; detail and copy create a usable clipboard', async () => {
    const { w, center, calls, state } = await mountHarness()
    const watched = watchCalls(center, ['pasteNodes', 'copyNodes', 'selectNode'])
    const before = invariants(center)
    rightClick(pane(w))
    await settle(2)
    expect(item('canvas.paste').getAttribute('aria-disabled')).toBe('true')
    expect(item('canvas.paste').title).toBe('')
    press(item('canvas.paste'))
    await settle(2)
    expect(invariants(center)).toBe(before)
    expect(watched.pasteNodes).toEqual([])
    await closeWithEscape()

    rightClick(card(w, 'gn_c'))
    await settle(2)
    item('node.detail').click()
    await settle(2)
    expect(watched.selectNode).toEqual([['f1', 'gn_c']])
    expect(center.state.views.f1.selectedNodeId).toBe('gn_c')
    expect(menuEl()).toBeNull()
    rightClick(card(w, 'gn_c'))
    await settle(2)
    item('node.copy').click()
    await settle(2)
    expect(watched.copyNodes).toEqual([['f1', ['gn_c']]])
    expect(graphOf(center).nodes).toHaveLength(4)
    expect(center.canPaste('f1')).toBe(true)
    rightClick(pane(w))
    await settle(2)
    expect(item('canvas.paste').getAttribute('aria-disabled')).toBe('false')
    item('canvas.paste').click()
    await settle(2)
    expect(watched.pasteNodes).toEqual([['f1']])
    expect(graphOf(center).nodes.filter(node => node.id.startsWith('tmp_')).map(node => [node.title, node.x, node.y])).toEqual([['C', 640, 40]])
    expect(calls).toEqual(noCalls())
    expect(state.drafts).toEqual([])
  })

  it('a Flow row (rename and delete planned) runs nothing, and a project row has no info item any more', async () => {
    const { calls } = await mountHarness()
    const row = document.createElement('div')
    document.body.appendChild(row)
    for (const [rowTarget, keys, reasons] of [
      [{ kind: 'flow', projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0001' }, ['flow.rename', 'flow.delete'], ['연결 예정', '연결 예정']],
      [{ kind: 'project', projectId: 'p' }, ['project.newGroup'], ['']],
    ] as const) {
      row.addEventListener('contextmenu', (event) => { connector().api.project(event, rowTarget, row, () => true) }, { once: true })
      const event = rightClick(row)
      await settle(2)
      expect(event.defaultPrevented).toBe(true)
      expect(items().map((entry) => [entry.dataset.key, entry.title])).toEqual(keys.map((name, i) => [name, reasons[i]]))
      for (const name of keys) if (item(name).getAttribute('aria-disabled') === 'true') item(name).click()
      await settle(2)
      expect(menuEl()).not.toBeNull()
      await closeWithEscape()
    }
    expect(item('flow.delete') ?? null).toBeNull()
    expect(calls).toEqual(noCalls())
  })
})
