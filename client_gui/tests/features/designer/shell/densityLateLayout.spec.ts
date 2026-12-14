import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { documentsFlow, lateLayoutServer, replacedRootFlow } from '@testkit/seed/features/designer/lateLayoutServer'
import {
  cardsAt, chooseDensity, disabled, flowTree, openFlow, shownDensity, startShellScene, tool, waitSaves,
} from '@testkit/seed/features/designer/shell/shellScene'
import { settle } from '@testkit/time/settle'

// Docs: R, CH (hidden), D where the user left them. Legacy: a v0.1 root replaced twice (0005-R) and two documents, where the user left them.
const DOCS = { R: 'doc:p.ui.0002.0001-R', D: 'doc:p.ui.0002.0003-D' }
const LEGACY = ['doc:p.ui.0003.0005-R', 'doc:p.ui.0003.0003-D', 'doc:p.ui.0003.0004-D']

function start() {
  const server = lateLayoutServer()
  server.flows['p.ui.0002'] = documentsFlow('p.ui.0002', {
    saved: { [DOCS.R]: [2000, 1500], 'doc:p.ui.0002.0002-CH': [2600, 1580], [DOCS.D]: [2300, 1540] },
  })
  server.flows['p.ui.0003'] = replacedRootFlow('p.ui.0003', {
    [LEGACY[0]]: [2000, 1500], [LEGACY[1]]: [2300, 1540], [LEGACY[2]]: [2600, 1580],
  })
  const scene = startShellScene({
    tree: flowTree([['p.ui.0002', 'Docs'], ['p.ui.0003', 'Legacy']]),
    canvas: server.canvas,
    document: server.document,
    saveAnswer: server.save,
  })
  return { server, scene }
}

/** Auto-layout from the Toolbar's alignment / layout ▾ or from the Edit menu (horizontal auto-align). */
async function autoLayoutCommand(w: VueWrapper, from: 'toolbar' | 'menu') {
  if (from === 'toolbar') {
    await w.get('[data-tool="arrange"]').trigger('click')
    await w.get('[data-test="designer-arrange-menu"] [data-arrange="edit.auto-layout-horizontal"]').trigger('click')
  } else {
    await w.get('[data-test="designer-menu"][data-menu="edit"]').trigger('click')
    await w.get('[data-test="designer-menu-sub"][data-sub="arrange"]').trigger('click')
    await w.get('[data-test="designer-menu-pop"][data-menu="edit"] [data-test="designer-menu-item"][data-command="edit.auto-layout-horizontal"]').trigger('click')
  }
  await settle(3)
}

// The last column is where horizontal auto-align puts the cards: Legacy has the root (the chain) at (0, 0) and the two documents in one row below it.
// Legacy unconnected area starts after the 108-point card and 108-point band gap.
const CASES = [
  ['toolbar', 'the whole Flow read', 'Docs', 'whole', [DOCS.R, DOCS.D], [[2000, 1500], [2300, 1540]], [[0, 0], [520, 0]]],
  ['menu', 'the whole Flow read', 'Docs', 'whole', [DOCS.R, DOCS.D], [[2000, 1500], [2300, 1540]], [[0, 0], [520, 0]]],
  ['toolbar', 'the root document read', 'Legacy', 'document', LEGACY, [[2000, 1500], [2300, 1540], [2600, 1580]], [[0, 0], [0, 216], [260, 216]]],
  ['menu', 'the root document read', 'Legacy', 'document', LEGACY, [[2000, 1500], [2300, 1540], [2600, 1580]], [[0, 0], [0, 216], [260, 216]]],
] as const

describe('Designer Shell density and Auto layout that waits on a read', () => {
  it.each(CASES)('%s: every density on a Flow Auto layout would read (%s) reads and moves nothing', async (from, _read, label, held, ids, left) => {
    const { server, scene } = start()
    const w = await scene.mount()
    await openFlow(w, label)
    expect(cardsAt(w, ids)).toEqual(left)
    server.hold[held] = true
    for (const level of ['wide', 'normal', 'free', 'narrow'] as const) {
      await chooseDensity(w, level, from)
      expect(await shownDensity(w)).toEqual([level, level])
      expect(server.heldCount()).toBe(0)
      expect(cardsAt(w, ids)).toEqual(left)
      expect(disabled(tool(w, 'edit.undo'))).toBe(true)
    }
    server.release()
    await settle(3)
    expect(cardsAt(w, ids)).toEqual(left)
    await waitSaves()
    expect(server.saves).toEqual([])
  })

  it.each(CASES)('%s: Auto layout waiting on %s (%s) is laid out at the directional layout spacing whatever density comes meanwhile', async (from, _read, label, held, ids, left, laidOut) => {
    const { server, scene } = start()
    const w = await scene.mount()
    await openFlow(w, label)
    server.hold[held] = true
    await autoLayoutCommand(w, from)
    expect(server.heldCount()).toBe(1)
    expect(cardsAt(w, ids)).toEqual(left)
    await chooseDensity(w, 'free', from)
    await chooseDensity(w, 'wide', from === 'toolbar' ? 'menu' : 'toolbar')
    expect(server.heldCount()).toBe(1)
    expect(cardsAt(w, ids)).toEqual(left)

    server.release()
    await settle(3)
    expect(cardsAt(w, ids)).toEqual(laidOut)
    expect(await shownDensity(w)).toEqual(['wide', 'wide'])
    expect(disabled(tool(w, 'edit.undo'))).toBe(false)
    await waitSaves()
    const saved = Object.fromEntries(server.saves.flatMap((save) => save.positions.map((p) => [p.node_key, [p.x, p.y]])))
    expect(Object.fromEntries(ids.map((id) => [id, saved[id]]))).toEqual(Object.fromEntries(ids.map((id, index) => [id, laidOut[index]])))
    await tool(w, 'edit.undo').trigger('click')
    await settle(3)
    expect(cardsAt(w, ids)).toEqual(left)
  })
})
