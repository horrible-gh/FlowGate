/**
 * The Designer context menu attached: the connector over a real Center session with an editable draft (fake source), the
 * real Center (Flow tabs + Vue Flow Canvas), the real Palette and the real menu view. Canvas entry point: the blank Canvas,
 * a card and a line, the first-step commands through the existing session paths, and the all-disabled menus.
 */
import { describe, expect, it } from 'vitest'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  card, connector, draftGraph, graphOf, invariants, line, mountHarness, pane,
} from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import {
  closeWithEscape, disabledKeys, hover, item, itemTexts, menuEl, press, rightClick, states,
} from '@testkit/seed/features/designer/contextMenu/menuDom'

describe('Designer context menu: Canvas', () => {
  it('blank Canvas: the mockup menu with add card (every built-in card), paste (no clipboard), select all and alignment; opening changes nothing', async () => {
    const { w, center } = await mountHarness()
    const before = invariants(center)
    const event = rightClick(pane(w), 120, 90)
    await settle(2)
    expect(event.defaultPrevented).toBe(true)
    expect(itemTexts()).toEqual(['＋ 카드 추가 ›', '▣ 붙여넣기', '▢ 전체 선택', '≡ 정렬 · 배치 ›'])
    // No card selected: the Edit menu refuses every alignment / layout, so the parent is disabled (no reason: a condition).
    expect(states()).toEqual([['canvas.addCard', 'false', ''], ['canvas.paste', 'true', ''], ['canvas.selectAll', 'false', ''], ['canvas.arrange', 'true', '']])
    expect(menuEl()!.querySelectorAll('[data-level="0"] [role="separator"]')).toHaveLength(2)
    hover(item('canvas.addCard'))
    await settle(2)
    expect(itemTexts(1)).toEqual(['기본 설계', '프로토콜', '로직', 'DB설계', '조사', '작업', '테스트', '확인', '실행', '합류', '서브플로우'].map((label) => `＋ ${label}`))
    expect(invariants(center)).toBe(before)
  })

  it('add card adds the chosen card at the right-clicked point through the drop path (save, undo, redo)', async () => {
    const { w, center, state } = await mountHarness({ saveDelay: 10 })
    rightClick(pane(w), 120, 90)
    await settle(2)
    const at = (connector().host.current.value!.model.target as { canvas: { x: number; y: number } }).canvas
    hover(item('canvas.addCard'))
    await settle(2)
    const clock = fakeClock()
    item('canvas.addCard:task', 1).click()
    await settle(2)
    expect(menuEl()).toBeNull()
    const added = graphOf(center).nodes.filter((node) => node.id.startsWith('tmp_'))
    expect(added).toHaveLength(1)
    expect([added[0].x, added[0].y, added[0].kind]).toEqual([at.x, at.y, 'task'])
    await clock.advance(30)
    await settle(2)
    expect(state.drafts.length).toBeGreaterThan(0)
    expect(center.undoEdit('f1')).toBe(true)
    expect(graphOf(center).nodes.filter((node) => node.x === at.x && node.y === at.y)).toHaveLength(0)
    expect(center.redoEdit('f1')).toBe(true)
    expect(graphOf(center).nodes.filter((node) => node.x === at.x && node.y === at.y)).toHaveLength(1)
  })

  it('select all runs the Edit menu path: select mode on, every card selected, nothing else changed', async () => {
    const { w, center, calls } = await mountHarness()
    const positions = graphOf(center).nodes.map((node) => [node.id, node.x, node.y])
    rightClick(pane(w))
    await settle(2)
    item('canvas.selectAll').click()
    await settle(2)
    expect(calls.selectAll).toEqual(['f1'])
    expect(center.selectMode.value).toBe(true)
    expect(center.state.views.f1.selectedNodeIds).toEqual(['gn_a', 'gn_b', 'gn_c', 'gn_lock'])
    expect(graphOf(center).nodes.map((node) => [node.id, node.x, node.y])).toEqual(positions)
    expect(center.state.edits.f1?.canUndo ?? false).toBe(false)
  })

  it('select all is disabled while the Edit menu would refuse it', async () => {
    const { w } = await mountHarness({ canSelectAll: false })
    rightClick(pane(w))
    await settle(2)
    expect(item('canvas.selectAll').getAttribute('aria-disabled')).toBe('true')
    item('canvas.selectAll').click()
    await settle(2)
    expect(menuEl()).not.toBeNull()
  })

  it('a card: delete removes that card through the Delete key path (undo restores it)', async () => {
    const { w, center } = await mountHarness()
    const before = invariants(center)
    rightClick(card(w, 'gn_c'))
    await settle(2)
    expect(invariants(center)).toBe(before)
    expect(itemTexts()).toEqual(['ⓘ 상세 보기', '▣ 복사', '# ID 복사', '× 삭제'])
    expect(states()).toEqual([['node.detail', 'false', ''], ['node.copy', 'false', ''], ['node.copyId', 'true', ''], ['node.delete', 'false', '']])
    expect(item('node.delete').classList.contains('danger')).toBe(true)
    item('node.delete').click()
    await settle(2)
    expect(graphOf(center).nodes.map((node) => node.id).sort()).toEqual(['gn_a', 'gn_b', 'gn_lock'])
    expect(graphOf(center).edges.map((edge) => edge.id)).toEqual(['ge_ab'])
    expect(center.undoEdit('f1')).toBe(true)
    expect(graphOf(center).nodes.map((node) => node.title).sort()).toEqual(['A', 'B', 'C', 'L'])
  })

  it('a discarded card: delete joins its neighbours; with several cards on both sides it is disabled with the reason under it', async () => {
    const { w, center, source } = await mountHarness()
    const show = async (extra: Array<[string, string]>) => {
      const base = draftGraph('f1')
      const nodes = base.nodes.map((node) => ({ ...node, structureEditable: true }))
      const added = extra.map(([from, to]) => ({ id: `${from}>${to}`, source: from, target: to, edgeClass: 'execution', editable: true }))
      source.loadGraph = async () => ({ ...base, ownership: 'graph', discards: { gn_b: true }, nodes: [...nodes, { ...nodes[2], id: 'gn_d', y: 220 }],
        edges: [...base.edges, ...added] }) as typeof base
      center.refreshFlow('f1')
      await settle(4)
      rightClick(card(w, 'gn_b'))
      await settle(2)
    }
    source.discardCard = async () => true
    await show([['gn_lock', 'gn_b'], ['gn_b', 'gn_d']])
    expect(item('node.delete').getAttribute('aria-disabled')).toBe('true')
    expect(item('node.delete').querySelector('[data-test="designer-context-hint"]')?.textContent).toBe('앞뒤 선을 먼저 정리하세요')
    await closeWithEscape()
    await show([])
    expect(item('node.delete').getAttribute('aria-disabled')).toBe('false')
    expect(item('node.delete').querySelector('[data-test="designer-context-hint"]')).toBeNull()
    item('node.delete').click()
    await settle(2)
    expect(graphOf(center).edges.map((edge) => [edge.source, edge.target])).toEqual([['gn_a', 'gn_c']])
  })

  it('copy ID copies the card\'s full display id (not its document id), also on a card without a document; a card with neither keeps it disabled', async () => {
    const { w, center, calls } = await mountHarness()
    const before = invariants(center)
    rightClick(card(w, 'gn_b'))
    await settle(2)
    expect(item('node.copyId').textContent).toContain('ID 복사')
    expect(item('node.copyId').getAttribute('aria-disabled')).toBe('false')
    item('node.copyId').click()
    await settle(2)
    expect(calls.copied).toEqual(['p.m.F1-2'])
    expect(menuEl()).toBeNull()
    expect(invariants(center)).toBe(before)
    // A numbered card without a document: enabled, its full id.
    rightClick(card(w, 'gn_a'))
    await settle(2)
    expect(item('node.copyId').getAttribute('aria-disabled')).toBe('false')
    item('node.copyId').click()
    await settle(2)
    expect(calls.copied).toEqual(['p.m.F1-2', 'p.m.F1-1'])
    rightClick(card(w, 'gn_c'))
    await settle(2)
    expect(item('node.copyId').getAttribute('aria-disabled')).toBe('true')
    item('node.copyId').click()
    await settle(2)
    expect(calls.copied).toHaveLength(2)
  })

  it('a locked card and a progressed line block destructive commands; Escape returns focus', async () => {
    const { w, center } = await mountHarness()
    const trigger = document.createElement('button')
    document.body.appendChild(trigger)
    for (const [element, keys] of [[card(w, 'gn_lock'), ['node.copyId', 'node.delete']], [line(w, 'ge_ab'), ['edge.disconnect']]] as const) {
      trigger.focus()
      const before = invariants(center)
      const event = rightClick(element)
      await settle(2)
      expect(event.defaultPrevented).toBe(true)
      const expected = keys.map(name => [name, 'true'])
      const lockedCard = keys[0] === 'node.copyId'
      expect(disabledKeys()).toEqual(lockedCard ? [['node.detail', 'false'], ['node.copy', 'false'], ...expected] : expected)
      // A locked card retains read/copy, while a progressed edge has no available action.
      expect(document.activeElement).toBe(item(lockedCard ? 'node.detail' : keys[0]))
      for (const name of keys) press(item(name))
      await settle(2)
      expect(menuEl()).not.toBeNull()
      await closeWithEscape()
      expect(menuEl()).toBeNull()
      expect(document.activeElement).toBe(trigger)
      expect(invariants(center)).toBe(before)
      expect(graphOf(center).nodes).toHaveLength(4)
      expect(graphOf(center).edges).toHaveLength(2)
    }
  })

  it('a line not gone through: disconnect removes it', async () => {
    const { w, center } = await mountHarness()
    rightClick(line(w, 'ge_bc'))
    await settle(2)
    expect(itemTexts()).toEqual(['⌁ 연결 끊기'])
    item('edge.disconnect').click()
    await settle(2)
    expect(graphOf(center).edges.map((edge) => edge.id)).toEqual(['ge_ab'])
  })

  it('a subflow has Rename and Remove alone, its start none, and a card inside goes out to the main Canvas', async () => {
    const never = () => new Promise<never>(() => {})
    const { w, center, source } = await mountHarness({ source: { loadWhole: never, saveWhole: never, moveCards: never, removeSubflow: never } })
    const base = draftGraph('f1')
    const as = (index: number, id: string, nodeType: string) => {
      const node = base.nodes[index]!
      return { ...node, id, kind: nodeType === 'document' ? 'task' : nodeType, structureEditable: true, definition: { ...node.definition!, nodeType, docType: null } }
    }
    const show = async (graph: object) => {
      source.loadGraph = async () => ({ ...base, ...graph }) as typeof base
      center.refreshFlow('f1')
      await settle(4)
    }
    await show({ nodes: [as(0, 'gn_s', 'subflow')], edges: [] })
    rightClick(card(w, 'gn_s'))
    await settle(2)
    expect(itemTexts()).toEqual(['✎ 이름 변경', '× 제거'])
    expect(states().at(-1)).toEqual(['subflow.remove', 'false', ''])
    await closeWithEscape()
    await show({ nodes: [as(0, 'gn_in', 'subflow_start'), as(1, 'gn_x', 'document')], edges: [], subflow: { nodeKey: 'gn_s', title: 'S', state: 'waiting', cards: 1, done: 0 } })
    rightClick(card(w, 'gn_in'))
    await settle(2)
    expect(menuEl()).toBeNull()
    rightClick(card(w, 'gn_x'))
    await settle(2)
    expect(itemTexts().slice(-2)).toEqual(['↗ 메인으로 꺼내기', '× 제거'])
  })

  it('takes a selection with the start and the end out to the main Canvas without those two', async () => {
    const never = () => new Promise<never>(() => {})
    const asked: unknown[] = []
    const base = draftGraph('f1')
    const as = (index: number, id: string, nodeType: string) => {
      const node = base.nodes[index]!
      return { ...node, id, state: 'waiting', kind: nodeType === 'document' ? 'task' : nodeType, structureEditable: true, definition: { ...node.definition!, nodeType, docType: null } }
    }
    const { w, center, source } = await mountHarness({ source: {
      loadWhole: async () => ({ version: 1, nodes: [], edges: [] }), saveWhole: never, removeSubflow: never,
      moveCards: (_p, _f, _version, keys, to) => { asked.push([keys, to]); return never() },
    } })
    source.loadGraph = async () => ({
      ...base, nodes: [as(0, 'gn_in', 'subflow_start'), as(1, 'gn_x', 'document'), as(2, 'gn_y', 'document'), as(3, 'gn_out', 'subflow_end')], edges: [],
      subflow: { nodeKey: 'gn_s', title: 'S', state: 'waiting', cards: 2, done: 0 },
    }) as unknown as typeof base
    center.openCanvas('f1', 'gn_s', undefined, 'S')
    await settle(4)
    const menuOf = async (nodeIds: string[], at: string) => {
      center.selectNodes('f1', nodeIds)
      await settle(2)
      rightClick(card(w, at))
      await settle(2)
      return item('multi.takeOut')
    }
    expect((await menuOf(['gn_in', 'gn_out'], 'gn_in')).getAttribute('aria-disabled')).toBe('true')
    await closeWithEscape()
    const takeOut = await menuOf(['gn_in', 'gn_x', 'gn_y', 'gn_out'], 'gn_in')
    expect(takeOut.getAttribute('aria-disabled')).toBe('false')
    takeOut.click()
    await settle(8)
    expect(asked).toEqual([[['gn_x', 'gn_y'], null]])
  })

  it('a not editable Canvas: add card shows disabled and runs nothing', async () => {
    const { w, center } = await mountHarness({ editable: false })
    rightClick(pane(w))
    await settle(2)
    expect(item('canvas.addCard').getAttribute('aria-disabled')).toBe('true')
    item('canvas.addCard').click()
    await settle(2)
    expect(document.querySelector('[data-designer-context-menu] [data-level="1"]')).toBeNull()
    expect(graphOf(center).nodes).toHaveLength(4)
  })
})
