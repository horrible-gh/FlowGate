/**
 * The Designer context menu attached: the multi-selection rule, the re-check before running, the invalidation rules, the
 * card run menu carried into the card menu, and the right-button guard on the Canvas root.
 */
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import FlowCanvas from '@/features/designer/center/canvas/FlowCanvas.vue'
import {
  card, draftGraph, graphOf, invariants, mountHarness, pane, tabEl, watchCalls,
} from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import { prepareCanvasEnvironment } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import {
  closeWithEscape, item, itemTexts, items, menuEl, press, rightClick, states,
} from '@testkit/seed/features/designer/contextMenu/menuDom'
import i18n from '@shared/i18n'

describe('Designer context menu: selection and invalidation', () => {
  // The multi-selection menu opens and consumes the signal; no single card command (and no run item), the selection,
  // select mode and cards unchanged.
  it('multi-selection: a selected card opens the multi menu (no single card command) and keeps the selection; a card outside is the single card menu', async () => {
    const { w, center, calls } = await mountHarness()
    center.setSelectMode(true)
    center.selectNodes('f1', ['gn_a', 'gn_b'])
    await settle(2)
    const before = invariants(center)
    const watched = watchCalls(center, ['removeNode'])
    const event = rightClick(card(w, 'gn_b'))
    await settle(2)
    expect(menuEl()).not.toBeNull()
    expect(event.defaultPrevented).toBe(true)
    expect(itemTexts()).toEqual(['⚙ 공통설정 편집', '▣ 복사', '≡ 정렬 ›', '× 삭제'])
    expect(states()).toEqual([
      ['multi.editSettings', 'true', '미구현'], ['multi.copy', 'true', '미구현'], ['multi.arrange', 'false', ''], ['multi.delete', 'true', '미구현'],
    ])
    expect(items().some((entry) => /^node\./.test(entry.dataset.key!))).toBe(false)
    for (const name of ['multi.editSettings', 'multi.copy', 'multi.delete']) press(item(name))
    await settle(2)
    expect(menuEl()).not.toBeNull()
    expect(watched.removeNode).toEqual([])
    expect(calls.arrange).toEqual([])
    expect(invariants(center)).toBe(before)
    expect(graphOf(center).nodes).toHaveLength(4)
    await closeWithEscape()
    expect(invariants(center)).toBe(before)

    rightClick(card(w, 'gn_c'))
    await settle(2)
    expect(itemTexts()).toEqual(['ⓘ 상세 보기', '▣ 복사', '# ID 복사', '× 삭제'])
    item('node.delete').click()
    await settle(2)
    expect(graphOf(center).nodes.map((node) => node.id).sort()).toEqual(['gn_a', 'gn_b', 'gn_lock'])
    expect(center.state.views.f1.selectedNodeIds).toEqual(['gn_a', 'gn_b'])
    expect(center.selectMode.value).toBe(true)
  })

  it('a selection or select mode change while the menu is open closes it; nothing runs', async () => {
    const { w, center } = await mountHarness()
    rightClick(card(w, 'gn_c'))
    await settle(2)
    const stale = item('node.delete')
    center.selectNode('f1', 'gn_a')
    await settle(2)
    expect(menuEl()).toBeNull()
    stale.click()
    await settle(2)
    expect(graphOf(center).nodes).toHaveLength(4)

    rightClick(pane(w))
    await settle(2)
    center.setSelectMode(true)
    await settle(2)
    expect(menuEl()).toBeNull()
  })

  it('re-checks before running: a card turned not removable after opening is not removed', async () => {
    const { w, center, state } = await mountHarness()
    rightClick(card(w, 'gn_c'))
    await settle(2)
    // A background re-read answers the same cards on a draft that is not editable any more; the menu stays open.
    state.editable = false
    center.refreshFlow('f1')
    await settle(2)
    expect(graphOf(center).draft?.editable).toBe(false)
    expect(menuEl()).not.toBeNull()
    item('node.delete').click()
    await settle(2)
    expect(graphOf(center).nodes.map((node) => node.id)).toContain('gn_c')
  })

  it('an area hidden (Dock collapsed, mode or tool switched), another active Flow or Project closes the menu', async () => {
    const { w, center, layout } = await mountHarness({ flows: ['f1', 'f2'] })
    rightClick(pane(w))
    await settle(2)
    expect(menuEl()).not.toBeNull()
    layout.value = 'left:collapsed'
    await settle(2)
    expect(menuEl()).toBeNull()
    rightClick(tabEl(w, 'f1'))
    await settle(2)
    expect(menuEl()).not.toBeNull()
    center.activateFlow('f1')
    await settle(2)
    expect(menuEl()).toBeNull()
    rightClick(tabEl(w, 'f1'))
    await settle(2)
    center.setProject('q')
    await settle(2)
    expect(menuEl()).toBeNull()
  })

  it('a graph change that removes the target closes the menu', async () => {
    const { w, center } = await mountHarness()
    rightClick(card(w, 'gn_c'))
    await settle(2)
    center.removeNode('f1', 'gn_c')
    await settle(2)
    expect(menuEl()).toBeNull()
  })

  it('carries the card\'s existing run menu (Hold set) into the card menu, run through the session', async () => {
    const { w, state } = await mountHarness({ hold: true })
    rightClick(card(w, 'gn_c'))
    await settle(2)
    const keys = items().map((entry) => entry.dataset.key)
    expect(keys).toEqual(['node.detail', 'node.copy', 'node.copyId', 'node.delete', 'node.run.holdSet'])
    expect(menuEl()!.querySelectorAll('[data-level="0"] [role="separator"]')).toHaveLength(3)
    expect(item('node.run.holdSet').textContent).toContain(i18n.global.t('gui.designer.center.card_menu.hold_set'))
    item('node.run.holdSet').click()
    await settle(2)
    expect(state.holds).toEqual([['gn_c', true]])
  })

  it('multi-selection on a server source (Hold, Time Machine): a selected card opens the multi menu without run items, runs nothing', async () => {
    const { w, center, state } = await mountHarness({ server: true })
    // The source does offer the run menu: a single card shows it (gn_a is done, the Time Machine can run).
    rightClick(card(w, 'gn_a'))
    await settle(2)
    expect(items().map((entry) => entry.dataset.key)).toEqual(['node.detail', 'node.copy', 'node.copyId', 'node.delete', 'node.run.holdSet', 'node.run.timeMachine'])
    expect(item('node.run.timeMachine').getAttribute('aria-disabled')).not.toBe('true')
    rightClick(card(w, 'gn_c'))
    await settle(2)
    expect(items().map((entry) => entry.dataset.key)).toEqual(['node.detail', 'node.copy', 'node.copyId', 'node.delete', 'node.run.holdSet'])
    expect(item('node.run.holdSet').getAttribute('aria-disabled')).not.toBe('true')

    center.setSelectMode(true)
    center.selectNodes('f1', ['gn_a', 'gn_c'])
    await settle(2)
    expect(menuEl()).toBeNull()
    const before = invariants(center)
    for (const id of ['gn_a', 'gn_c']) {
      const event = rightClick(card(w, id))
      await settle(2)
      expect(event.defaultPrevented).toBe(true)
      expect(items().map((entry) => entry.dataset.key)).toEqual(['multi.editSettings', 'multi.copy', 'multi.arrange', 'multi.delete'])
      for (const name of ['multi.editSettings', 'multi.copy', 'multi.delete']) item(name).click()
      await settle(2)
      await closeWithEscape()
      expect(menuEl()).toBeNull()
    }
    expect(invariants(center)).toBe(before)
    expect(graphOf(center).nodes).toHaveLength(4)
    // No Hold was written, the run was not touched and the Time Machine did not run.
    expect(state.holds).toEqual([])
    expect(state.runs).toEqual([])
    expect(center.timeMachine.value).toBeNull()
  })
})

describe('Designer context menu: Canvas right-button guard', () => {
  function record(element: Element) {
    const seen: string[] = []
    for (const type of ['pointerdown', 'pointerup', 'mousedown', 'mousemove', 'mouseup']) {
      element.addEventListener(type, (event) => seen.push(`${type}:${(event as MouseEvent).button}`))
    }
    return seen
  }
  const press2 = (element: Element, type: string, button: number, buttons: number) =>
    element.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, button, buttons, clientX: 30, clientY: 30 }))

  it('a right press, its held move and release never reach Vue Flow; the press is relayed once to the document', async () => {
    const { w, center } = await mountHarness()
    const before = invariants(center)
    const onCard = record(card(w, 'gn_a'))
    const onPane = record(pane(w))
    const relayed: string[] = []
    const relay = (event: Event) => relayed.push(event.type)
    document.addEventListener('mousedown', relay)
    for (const target of [card(w, 'gn_a'), pane(w)]) {
      press2(target, 'pointerdown', 2, 2)
      press2(target, 'mousedown', 2, 2)
      press2(target, 'mousemove', 0, 2)
      press2(target, 'mouseup', 2, 0)
    }
    document.removeEventListener('mousedown', relay)
    expect(onCard).toEqual([])
    expect(onPane).toEqual([])
    expect(relayed).toEqual(['mousedown', 'mousedown'])
    // The left button still reaches the card and the pane (pointer events: Vue Flow's own d3 handlers listen to the
    // mouse events, which a synthetic jsdom event without a view cannot drive).
    press2(card(w, 'gn_a'), 'pointerdown', 0, 1)
    press2(card(w, 'gn_a'), 'pointerup', 0, 0)
    expect(onCard).toEqual(['pointerdown:0', 'pointerup:0'])
    expect(onPane).toEqual(['pointerdown:0', 'pointerup:0'])
    await settle(2)
    expect(invariants(center)).toBe(before)
  })

  it('a Canvas mounted outside the Designer (no menu provided) has no guard and no menu', async () => {
    prepareCanvasEnvironment()
    const { wrapper } = await mountApp(FlowCanvas, {
      props: { flowId: 'f1', flowName: 'F1', graph: draftGraph('f1'), viewport: null, selectedNodeId: null, sample: false },
    })
    await settle(2)
    const cardElement = wrapper.get('.vue-flow__node[data-id="gn_a"]').element
    const onCard = record(cardElement)
    press2(cardElement, 'pointerdown', 2, 2)
    expect(onCard).toEqual(['pointerdown:2'])
    const event = rightClick(wrapper.get('.vue-flow__pane').element)
    expect(event.defaultPrevented).toBe(false)
    expect(menuEl()).toBeNull()
  })
})
