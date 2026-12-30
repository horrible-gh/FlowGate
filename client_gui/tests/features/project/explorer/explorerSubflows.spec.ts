import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import {
  NODES, clickRow, doubleClickRow, expandGroup, line, mountExplorer, row, serveTree, treeReads,
} from '@testkit/seed/features/project/explorer/explorerTree'
import { fakeClock } from '@testkit/time/fakeClock'
import { CANVAS_CLIENT_ID } from '@shared/canvasClient'

const FLOW = 'p.ui.0001'
const sub = (node_key: string, cardNo: number, name: string, done: number, state: string) =>
  ({ node_key, card_ref: { local: `#${cardNo}` }, name, cards: 3, done, state })

/** The tree read with subflows on the first Flow, as the server lists them. */
const withSubflows = (...subflows: unknown[]) => NODES.map((node) => ((node as { id?: string }).id === FLOW ? { ...node, subflows } : node))

const SUBFLOWS = [sub('gn_2', 9, 'Refund', 0, 'conflict'), sub('gn_1', 4, 'Payment', 1, 'running'), sub('gn_3', 12, 'Mail', 2, 'intervention')]

const ROW = '[data-test="project-explorer-subflow"]'
const shown = (w: VueWrapper) => w.findAll(ROW).map((r) => [
  r.get('[data-test="project-explorer-label"]').text(),
  r.get('[data-test="project-explorer-subflow-progress"]').text(),
  r.find('[data-test="project-explorer-subflow-state"]').exists() ? r.get('[data-test="project-explorer-subflow-state"]').attributes('aria-label') : null,
])

async function mountOpen(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const w = await mountExplorer({ projectId: 'p', ...props })
  await expandGroup(w, 'UI 개선')
  return w
}

describe('ProjectExplorer — subflows of a Flow', () => {
  it('lists them one level under the Flow in number order, with progress and a different icon per state', async () => {
    serveTree(withSubflows(...SUBFLOWS))
    const w = await mountOpen()
    expect(shown(w)).toEqual([['Payment', '1/3', '진행 중'], ['Refund', '0/3', '충돌'], ['Mail', '2/3', '개입 필요']])
    expect(w.get(ROW).attributes('aria-level')).toBe('4')
    const icons = w.findAll('[data-test="project-explorer-subflow-state"] path').map((path) => path.attributes('d'))
    expect(new Set(icons).size).toBe(3)
    // A Flow without subflows is the plain row it was.
    expect(row(w, 'Canvas').attributes('aria-expanded')).toBeUndefined()
  })

  it('a click opens the inside; the Flow row goes back to the main Canvas from there', async () => {
    serveTree(withSubflows(...SUBFLOWS))
    const w = await mountOpen()
    await clickRow(w, 'Payment')
    const flow = { projectId: 'p', groupId: 'module:p:ui', flowId: FLOW, flowName: 'Designer v0.2' }
    expect(w.emitted('activate-flow')).toEqual([[{ ...flow, subflowKey: 'gn_1', subflowName: 'Payment' }]])

    await w.setProps({ activeFlowId: FLOW, activeSubflowKey: 'gn_1' })
    expect(row(w, 'Payment').attributes('aria-current')).toBe('true')
    expect(row(w, 'Designer v0.2').attributes('aria-current')).toBeUndefined()
    // The open mark is on the subflow line, the selected mark on its Flow: never both on one line.
    expect(line(w, 'Payment').classes()).toContain('is-active')
    expect(line(w, 'Payment').classes()).not.toContain('is-selected')
    expect(line(w, 'Designer v0.2').classes()).toContain('is-selected')
    expect(line(w, 'Designer v0.2').classes()).not.toContain('is-active')
    await doubleClickRow(w, 'Designer v0.2')
    expect(w.emitted('activate-flow')!.at(-1)).toEqual([{ ...flow, subflowKey: null }])
  })

  it('only the caret folds them, and a folded Flow is not reported as an open Group', async () => {
    serveTree(withSubflows(...SUBFLOWS))
    const w = await mountOpen()
    await clickRow(w, 'Designer v0.2')
    expect(w.findAll(ROW)).toHaveLength(3)
    const reported = w.emitted('update:expanded')!.length
    await row(w, 'Designer v0.2').get('[data-test="project-explorer-caret"]').trigger('click')
    expect(w.findAll(ROW)).toHaveLength(0)
    expect(w.emitted('update:expanded')).toHaveLength(reported)
  })

  it('follows the open Flow at once: every row from the main Canvas, one row from the inside', async () => {
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen({ activeFlowId: FLOW })
    const live = (nodeKey: string, name: string, done: number, state: string) => ({ nodeKey, name, ref: null, cards: 3, done, state })
    await w.setProps({ openSubflows: { flowId: FLOW, rows: [live('gn_1', 'Payment', 3, 'done'), live('gn_9', 'New', 0, 'waiting')], complete: true } })
    expect(shown(w)).toEqual([['Payment', '3/3', null], ['New', '0/3', null]])
    await w.setProps({ openSubflows: { flowId: FLOW, rows: [live('gn_9', 'New', 1, 'running')], complete: false } })
    expect(shown(w)).toEqual([['Payment', '3/3', null], ['New', '1/3', '진행 중']])
    expect(treeReads()).toHaveLength(1)
  })

  it('shows none in a picker without a Canvas', async () => {
    serveTree(withSubflows(...SUBFLOWS))
    const w = await mountOpen({ cardSearch: false })
    expect(w.findAll(ROW)).toHaveLength(0)
  })

  it('reads the tree once per burst of run events of a Flow with subflows', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen()
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows(sub('gn_1', 4, 'Payment', 2, 'running')))
    stream.emit('graph_run_status_changed', { groupId: FLOW })
    stream.emit('ai_invoke_finished', { groupId: FLOW })
    stream.emit('ai_invoke_finished', { groupId: 'p.ui.0002' })
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(2)
    expect(shown(w)).toEqual([['Payment', '2/3', '진행 중']])
  })

  it('reads the tree again when a card inside changes without an AI, and not for a card of the main Canvas', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen()
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows(sub('gn_1', 4, 'Payment', 2, 'intervention')))
    stream.emit('graph_node_state_changed', { groupId: FLOW, payload: { flow_id: FLOW, node_key: 'gn_5' } })
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(1)
    stream.emit('graph_node_state_changed', { groupId: FLOW, payload: { flow_id: FLOW, node_key: 'gn_6', subflow_key: 'gn_1' } })
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(2)
    expect(shown(w)).toEqual([['Payment', '2/3', '개입 필요']])
  })

  it('reads the tree again when cards are moved in or out elsewhere, and not when they only change place', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen()
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows({ ...sub('gn_1', 4, 'Payment', 1, 'running'), cards: 5 }))
    const changed = (reason: string) =>
      stream.emit('graph_canvas_changed', { groupId: FLOW, payload: { flow_id: FLOW, reason, origin_client_id: 'other' } })
    changed('layout')
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(1)
    changed('draft')
    changed('revision')
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(2)
    expect(shown(w)).toEqual([['Payment', '1/5', '진행 중']])
  })

  it('shows the first subflow another tab places, and reads nothing for a draft of this tab', async () => {
    const stream = projectEventFrames()
    serveTree(NODES)
    const w = await mountOpen()
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows(sub('gn_1', 4, 'Payment', 0, 'waiting')))
    const saved = (origin: string) =>
      stream.emit('graph_canvas_changed', { groupId: FLOW, payload: { flow_id: FLOW, reason: 'draft', origin_client_id: origin } })
    saved(CANVAS_CLIENT_ID)
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(1)
    saved('other')
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(2)
    expect(shown(w)).toEqual([['Payment', '0/3', null]])
  })

  it('counts the cards again when the open inside is edited, and keeps the count while only its places change', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen({ activeFlowId: FLOW })
    const inside = (cards: number, done = 0) => ({
      flowId: FLOW, rows: [{ nodeKey: 'gn_1', name: 'Payment', ref: '#4', cards, done, state: 'waiting' }], complete: false,
    })
    await w.setProps({ openSubflows: inside(1) })
    expect(shown(w)).toEqual([['Payment', '0/1', null]])
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows({ ...sub('gn_1', 4, 'Payment', 0, 'waiting'), cards: 2 }))
    stream.emit('graph_canvas_changed', { groupId: FLOW, payload: { flow_id: FLOW, reason: 'draft', origin_client_id: CANVAS_CLIENT_ID } })
    await clock.advance(1000)
    expect(shown(w)).toEqual([['Payment', '0/2', null]])
    await w.setProps({ openSubflows: inside(1) })
    expect(shown(w)).toEqual([['Payment', '0/2', null]])
    await w.setProps({ openSubflows: inside(2, 1) })
    expect(shown(w)).toEqual([['Payment', '1/2', null]])
  })

  it('keeps the row of an open inside that the tree just read does not have yet', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1]))
    const w = await mountOpen({ activeFlowId: FLOW })
    await w.setProps({ openSubflows: { flowId: FLOW, rows: [{ nodeKey: 'gn_9', name: 'New', ref: '#15', cards: 0, done: 0, state: 'waiting' }], complete: false } })
    stream.open()
    const clock = fakeClock()
    stream.emit('graph_canvas_changed', { groupId: FLOW, payload: { flow_id: FLOW, reason: 'draft', origin_client_id: CANVAS_CLIENT_ID } })
    await clock.advance(1000)
    expect(treeReads()).toHaveLength(2)
    expect(shown(w)).toEqual([['Payment', '1/3', '진행 중'], ['New', '0/0', null]])
  })

  it('a card moved from the shown inside to another subflow changes that row too', async () => {
    const stream = projectEventFrames()
    serveTree(withSubflows(SUBFLOWS[1], SUBFLOWS[0]))
    const w = await mountOpen({ activeFlowId: FLOW })
    const live = (nodeKey: string, name: string, cards: number) => ({ nodeKey, name, ref: null, cards, done: 0, state: 'waiting' })
    await w.setProps({ openSubflows: { flowId: FLOW, rows: [live('gn_1', 'Payment', 3), live('gn_2', 'Refund', 3)], complete: true } })
    await w.setProps({ openSubflows: { flowId: FLOW, rows: [live('gn_1', 'Payment', 2)], complete: false } })
    stream.open()
    const clock = fakeClock()
    serveTree(withSubflows({ ...sub('gn_1', 4, 'Payment', 0, 'waiting'), cards: 2 }, { ...sub('gn_2', 9, 'Refund', 0, 'waiting'), cards: 4 }))
    stream.emit('graph_canvas_changed', { groupId: FLOW, payload: { flow_id: FLOW, reason: 'draft', origin_client_id: CANVAS_CLIENT_ID } })
    await clock.advance(1000)
    expect(shown(w)).toEqual([['Payment', '0/2', null], ['Refund', '0/4', null]])
  })
})
