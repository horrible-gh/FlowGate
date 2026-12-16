import { beforeEach, describe, expect, it } from 'vitest'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  mountCanvasScreen,
  runDueSaves,
  selectionGraph,
  selectionIds,
  selectionSession,
} from '@testkit/seed/features/designer/center/canvasSelectionFixtures'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

let saves: FlowLayoutChange[]
let graph: FlowGraph
let center: DesignerCenterSession
let clock: FakeClock

beforeEach(() => {
  saves = []
  graph = selectionGraph()
  clock = fakeClock()
})

const selection = () => selectionIds(center)

async function mountCanvas() {
  center = selectionSession(() => graph, saves)
  return mountCanvasScreen(center)
}

describe('Center session — Selection actions', () => {
  it('selectNodes keeps only Nodes of the Graph; selectNode is a one-Node Selection', async () => {
    await mountCanvas()
    center.selectNodes('f1', ['b', 'gone', 'a'])
    expect(selection()).toEqual(['b', 'a'])
    expect(center.activeView.value!.selectedNodeId).toBeNull()
    expect(center.activeSelectedNode.value).toBeNull()
    center.selectNode('f1', 'a')
    expect(selection()).toEqual(['a'])
    expect(center.activeSelectedNode.value?.id).toBe('a')
    center.selectNodes('zzz', ['a'])
    expect(Object.keys(center.state.views)).toEqual(['f1'])
  })

  it('selectAll takes every card in select mode; turning the mode off only drops the multi-Selection', async () => {
    await mountCanvas()
    expect(center.selectMode.value).toBe(false)
    expect(center.selectAll('f1')).toBe(true)
    expect(center.selectMode.value).toBe(true)
    expect(selection()).toEqual(['a', 'b', 'c'])
    expect(center.activeSelection.value).toBeNull()
    const before = JSON.stringify(center.state.graphs.f1)

    center.setSelectMode(false)
    expect(center.selectMode.value).toBe(false)
    expect(selection()).toEqual([])
    expect(JSON.stringify(center.state.graphs.f1)).toBe(before)
    await runDueSaves(clock)
    expect(saves).toEqual([])

    // A one-Node Selection survives the switch.
    center.setSelectMode(true)
    center.selectNodes('f1', ['b'])
    center.setSelectMode(false)
    expect(selection()).toEqual(['b'])
    expect(center.selectAll('zzz')).toBe(false)
  })

  it('a re-read Graph keeps only the selected Nodes it still has', async () => {
    await mountCanvas()
    center.selectNodes('f1', ['a', 'b', 'c'])
    graph = { ...selectionGraph(), nodes: selectionGraph().nodes.filter((n) => n.id !== 'b') }
    center.retryGraph('f1')
    await settle(4)
    expect(selection()).toEqual(['a', 'c'])
  })
})
