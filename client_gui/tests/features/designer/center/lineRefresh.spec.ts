import { describe, expect, it } from 'vitest'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { argsOf } from '@testkit/seed/features/designer/center/centerSessionFake'
import { graphOf } from '@testkit/seed/features/designer/center/canvas/lineBandGraphs'
import { recordCalls } from '@testkit/seed/features/git/gitSourceFake'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec } from '@/features/palette/paletteCatalog'

const DRAFT_SAVE_DELAY = 10

/** A read after a save: D (and its arrow e3) on line `lineNo`; line 2 also chose A -> D to continue. */
function linesRead(lineNo: number): FlowGraph {
  const graph = graphOf()
  return {
    ...graph,
    nodes: graph.nodes.map((n) => (n.id === 'D' ? { ...n, line: { lineNo, suffix: `_0${lineNo}`, head: true, pinned: false } } : n)),
    edges: graph.edges.map((e) => (e.id === 'e3' ? { ...e, lineNo } : e)),
    lines: { ...graph.lines!, mainlines: lineNo === 2 ? [{ source: 'A', target: 'D' }] : [] },
  }
}

/** The first read answers at once; every later read waits until the test answers it (`reads`). */
function setupSession() {
  const reads: Array<Deferred<FlowGraph>> = []
  let first = true
  const recorded = recordCalls<FlowGraphSource>({
    isSample: false,
    loadGraph: () => {
      if (first) {
        first = false
        return Promise.resolve(graphOf())
      }
      const read = deferred<FlowGraph>()
      reads.push(read)
      return read.promise
    },
    saveDraft: async (_p: string, _f: string, version: number, content: FlowDraftContent) => {
      const keyMap: Record<string, string> = {}
      content.nodes.filter((n) => n.isNew).forEach((n, i) => (keyMap[n.key] = `gn_new${version}${i}`))
      content.edges.filter((e) => e.isNew).forEach((e, i) => (keyMap[e.key] = `ge_new${version}${i}`))
      return { version: version + 1, keyMap }
    },
    setLineMainline: async () => {},
  })
  const center = createDesignerCenterSession({
    source: recorded.source,
    draftSaveDelayMs: DRAFT_SAVE_DELAY,
    readDrop: () => paletteNodeSpec(paletteItemDefinition(DEFAULT_PALETTE_ITEMS.find((item) => item.id === 'task')!, 'T')),
  })
  center.setProject('p1')
  center.openFlow({ projectId: 'p1', flowId: 'f1', flowName: 'F1' })
  return { center, calls: recorded.calls, reads }
}

const drop = { getData: () => '' } as Pick<DataTransfer, 'getData'> as DataTransfer

function shownLines(center: DesignerCenterSession) {
  const load = center.state.graphs.f1
  if (load?.status !== 'ready') throw new Error('not ready')
  return {
    d: load.graph.nodes.find((n) => n.id === 'D')?.line?.lineNo,
    e3: load.graph.edges.find((e) => e.id === 'e3')?.lineNo,
    mainlines: load.graph.lines?.mainlines,
  }
}

describe('line refresh after draft saves keeps the latest lines', () => {
  it('drops the refresh of the first save when it answers after the refresh of the second save', async () => {
    const clock = fakeClock()
    const { center, reads } = setupSession()
    await settle(4)
    expect(shownLines(center).d).toBe(3)

    expect(center.dropOnCanvas('f1', drop, 400, 300)).toBe(true)
    await clock.advance(DRAFT_SAVE_DELAY * 2) // the first save is stored and its line refresh goes out
    await settle(4)
    const firstRefresh = reads[reads.length - 1]
    expect(firstRefresh).toBeDefined()

    expect(center.dropOnCanvas('f1', drop, 600, 300)).toBe(true)
    await clock.advance(DRAFT_SAVE_DELAY * 2) // the second save is stored and its line refresh goes out
    await settle(4)
    const secondRefresh = reads[reads.length - 1]
    expect(secondRefresh).not.toBe(firstRefresh)
    expect(center.state.edits.f1.status).toBe('idle')

    secondRefresh.resolve(linesRead(2))
    await settle(4)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })

    firstRefresh.resolve(linesRead(3)) // an older answer, no save busy any more
    await settle(4)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })
  })

  it('drops a refresh that went out before the continue-original-line choice changed the lines', async () => {
    const clock = fakeClock()
    const { center, calls, reads } = setupSession()
    await settle(4)
    expect(center.dropOnCanvas('f1', drop, 400, 300)).toBe(true)
    await clock.advance(DRAFT_SAVE_DELAY * 2)
    await settle(4)
    const staleRefresh = reads[reads.length - 1]
    expect(staleRefresh).toBeDefined()

    expect(await center.continueLine('f1', 'e3')).toBe(true)
    expect(argsOf(calls, 'setLineMainline')).toEqual([['p1', 'f1', 'A', 'D']])
    const reread = reads[reads.length - 1] // the Flow read again after the line change
    expect(reread).not.toBe(staleRefresh)
    reread.resolve(linesRead(2))
    await settle(4)
    expect(shownLines(center).d).toBe(2)

    staleRefresh.resolve(linesRead(3))
    await settle(4)
    expect(shownLines(center)).toEqual({ d: 2, e3: 2, mainlines: [{ source: 'A', target: 'D' }] })
  })
})
