import { beforeEach, describe, expect, it } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { subflowEditServer } from '@testkit/seed/features/designer/center/subflowEditServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

const DRAIN_MS = 5000
let clock: FakeClock

async function open(fake: ReturnType<typeof subflowEditServer>, inside = false): Promise<DesignerCenterSession> {
  const readDrop = () => ({ nodeType: 'document', docType: 'T', paletteItemId: 'task', label: 'new', kind: 'task' })
  const center = createDesignerCenterSession({ source: fake.source, layoutSaveDelayMs: 50, draftSaveDelayMs: 50, readDrop })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
  await clock.advance(DRAIN_MS)
  if (inside) {
    center.openCanvas('f1', 'gn_s')
    await clock.advance(DRAIN_MS)
  }
  return center
}

const shown = (center: DesignerCenterSession) => {
  const load = center.state.graphs.f1
  return load?.status === 'ready' ? load.graph.nodes.map((node) => node.id) : []
}

beforeEach(() => { clock = fakeClock() })

describe('Center session: cards into and out of a subflow', () => {
  it('moves cards in by the server, and undo / redo put everything back and forth', async () => {
    const fake = subflowEditServer()
    const center = await open(fake)
    center.commitViewport('f1', { x: 5, y: 6, zoom: 0.7 })
    const before = fake.drawn()

    expect(center.moveCards('f1', ['gn_a'], 'gn_s')).toBe(true)
    await clock.advance(DRAIN_MS)
    const after = fake.drawn()
    expect(shown(center)).toEqual(['gn_r', 'gn_s', 'gn_z'])
    expect(after.arrows).toContain('gn_c>gn_a')
    expect(after.places.filter((at) => !at.startsWith('gn_a@'))).toEqual(before.places.filter((at) => !at.startsWith('gn_a@')))
    expect(center.activeView.value).toMatchObject({ viewport: { x: 5, y: 6, zoom: 0.7 }, selectedNodeId: 'gn_s' })

    expect(center.undoEdit('f1')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
    expect(center.activeEdit.value).toMatchObject({ canUndo: false, canRedo: true })
    expect(center.redoEdit('f1')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(after)
    expect(center.undoEdit('f1')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
  })

  it('takes several cards out, keeps an earlier edit undoable, and selects nothing', async () => {
    const fake = subflowEditServer()
    const center = await open(fake, true)
    const start = fake.drawn()
    center.moveNode('f1', 'gn_b', 220, 40)
    expect(center.moveCards('f1', ['gn_b', 'gn_c'], null)).toBe(true)
    // Nothing else changes the draft until the Flow is read again.
    expect(center.removeNode('f1', 'gn_b')).toBe(false)
    await clock.advance(DRAIN_MS)
    expect(shown(center)).toEqual(['gn_in', 'gn_out'])
    expect(center.activeView.value!.selectedNodeIds).toEqual([])
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(shown(center).sort()).toEqual(['gn_b', 'gn_c', 'gn_in', 'gn_out'])
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(start)
  })

  it('leaves the start and the end inside when they are among the cards taken out', async () => {
    const fake = subflowEditServer()
    let center = await open(fake, true)
    const start = fake.drawn()
    const all = ['gn_in', 'gn_b', 'gn_c', 'gn_out']
    const out = (...keys: string[]) => center.canMoveCards('f1', keys, null)
    expect([out(...all), out('gn_in', 'gn_b'), out('gn_in', 'gn_out'), out('gn_out'), out()]).toEqual([true, true, false, false, false])
    expect(center.moveCards('f1', ['gn_in', 'gn_out'], null)).toBe(false)
    expect(center.moveCards('f1', all, null)).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(fake.server.calls).toEqual([['move', ['gn_b', 'gn_c'], null]])
    expect(shown(center)).toEqual(['gn_in', 'gn_out'])
    const after = fake.drawn()
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(start)
    center.redoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(after)

    const progressed = subflowEditServer()
    progressed.status({ gn_b: 'done' })
    center = await open(progressed, true)
    expect([out(...all), center.moveCards('f1', all, null), progressed.server.calls]).toEqual([false, false, []])
  })

  it('takes only cards that may go', async () => {
    const fake = subflowEditServer()
    let center = await open(fake)
    const into = (...keys: string[]) => center.canMoveCards('f1', keys, 'gn_s')
    expect([into('gn_a'), into('gn_r'), into('gn_a', 'gn_r'), into('gn_s'), center.canMoveCards('f1', ['gn_a'], null)])
      .toEqual([true, false, false, false, false])
    for (const states of [{ gn_a: 'done' }, { gn_a: 'rejected' }, { gn_b: 'open' }, { gn_z: 'open' }]) {
      fake.status(states as Record<string, string>)
      center = await open(fake)
      expect([states, into('gn_a')]).toEqual([states, false])
    }
    fake.status({})
    fake.server.run = { ...fake.server.run, status: 'paused' }
    center = await open(fake)
    expect(into('gn_a')).toBe(false)
    expect(center.moveCards('f1', ['gn_a'], 'gn_s')).toBe(false)
    expect(center.moveNodes('f1', [{ nodeId: 'gn_a', x: 210, y: 10 }])).toBe(true)
  })

  it('shows what is stored after a refusal, without an undo entry', async () => {
    const fake = subflowEditServer()
    const center = await open(fake)
    const before = fake.drawn()
    fake.server.refuseMove = 'subflow_card_started'
    center.moveCards('f1', ['gn_a'], 'gn_s')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
    expect(center.activeEdit.value).toMatchObject({ canUndo: false, notice: null })
    fake.server.refuseMove = null
    expect(center.moveCards('f1', ['gn_a'], 'gn_s')).toBe(true)
  })

  it('keeps the earlier edits undoable after a refusal, unless the draft was changed elsewhere', async () => {
    const fake = subflowEditServer()
    const center = await open(fake)
    const step = async (act: () => unknown) => {
      act()
      await clock.advance(DRAIN_MS)
    }
    await step(() => center.removeEdge('f1', 'ge_sz'))
    fake.server.refuseMove = 'subflow_card_started'
    await step(() => center.moveCards('f1', ['gn_a'], 'gn_s'))
    expect(center.activeEdit.value).toMatchObject({ canUndo: true, canRedo: false })
    fake.server.refuseMove = null
    await step(() => center.moveCards('f1', ['gn_a'], 'gn_s'))
    // A refused undo is the only step that is gone.
    fake.server.refuseMove = 'subflow_card_started'
    await step(() => center.undoEdit('f1'))
    expect(shown(center)).toEqual(['gn_r', 'gn_s', 'gn_z'])
    expect(center.activeEdit.value).toMatchObject({ canUndo: true, canRedo: false })
    await step(() => center.undoEdit('f1'))
    expect(fake.drawn().arrows).toContain('gn_s>gn_z')
    expect(center.activeEdit.value).toMatchObject({ canUndo: false, canRedo: true })
    fake.server.version += 1
    await step(() => center.moveCards('f1', ['gn_z'], 'gn_s'))
    expect(center.activeEdit.value).toMatchObject({ canUndo: false, canRedo: false })
  })
})

describe('Center session: the undo / redo of each Canvas', () => {
  async function movedIn() {
    const fake = subflowEditServer()
    const center = await open(fake)
    const before = fake.drawn()
    center.moveCards('f1', ['gn_a'], 'gn_s')
    await clock.advance(DRAIN_MS)
    const show = async (canvas: string | null) => {
      center.openCanvas('f1', canvas)
      await clock.advance(DRAIN_MS)
      return center.activeEdit.value
    }
    return { fake, center, before, show }
  }

  it('is there again when the Canvas is shown again', async () => {
    const { fake, center, before, show } = await movedIn()
    expect(await show('gn_s')).toMatchObject({ canUndo: false })
    // Left before its save goes out.
    center.removeEdge('f1', 'ge_in1')
    expect(await show(null)).toMatchObject({ canUndo: true })
    expect(fake.drawn().arrows).not.toContain('gn_b>gn_c')
    expect(await show('gn_s')).toMatchObject({ canUndo: true })
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn().arrows).toContain('gn_b>gn_c')
    await show(null)
    expect(center.undoEdit('f1')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
    // The edit of two Canvases changed the inside too: nothing there goes back past it.
    expect(await show('gn_s')).toMatchObject({ canUndo: false, canRedo: false })
  })

  it('is gone when the draft was changed elsewhere meanwhile', async () => {
    const { fake, show } = await movedIn()
    await show('gn_s')
    fake.server.version += 1
    expect(await show(null)).toMatchObject({ canUndo: false, canRedo: false })
  })

  it('takes no move back whose card was removed on the other Canvas', async () => {
    const { fake, center, show } = await movedIn()
    await show('gn_s')
    expect(center.removeNode('f1', 'gn_a')).toBe(true)
    expect(await show(null)).toMatchObject({ canUndo: true })
    const drawn = fake.drawn()
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(drawn)
    expect(fake.server.calls).toHaveLength(1)
    expect(center.activeEdit.value).toMatchObject({ canUndo: false, canRedo: false })
  })
})

describe('Center session: removing a subflow', () => {
  it('removes an empty one at once and undoes it', async () => {
    const fake = subflowEditServer({ empty: true })
    const center = await open(fake)
    const before = fake.drawn()
    expect(center.removeNode('f1', 'gn_s')).toBe(true)
    expect(center.subflowDialog.value).toBeNull()
    await clock.advance(DRAIN_MS)
    expect(fake.drawn().arrows).toEqual(['gn_a>gn_z', 'gn_r>gn_a'])
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
  })

  it('asks with the number of cards inside; the cards come back as new ones and can go again', async () => {
    const fake = subflowEditServer()
    const center = await open(fake)
    const before = fake.drawn()
    center.removeNode('f1', 'gn_s')
    expect(center.subflowDialog.value).toMatchObject({ kind: 'remove', count: 2 })
    expect(fake.server.calls).toEqual([])
    center.confirmSubflowDialog()
    await clock.advance(DRAIN_MS)
    expect(shown(center)).toEqual(['gn_r', 'gn_a', 'gn_z'])
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.drawn()).toEqual(before)
    const back = shown(center).find((key) => !['gn_r', 'gn_a', 'gn_z'].includes(key))!
    center.redoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(fake.server.calls.at(-1)).toEqual(['remove', back])
  })

  it('offers no removal once a card inside has progressed, and renames the card', async () => {
    const fake = subflowEditServer()
    let center = await open(fake)
    expect(center.subflowMenu('f1', 'gn_s')).toEqual({ rename: true, remove: true })
    expect(center.subflowMenu('f1', 'gn_a')).toBeNull()
    center.askSubflowRename('f1', 'gn_s')
    center.confirmSubflowDialog('Payment')
    await clock.advance(DRAIN_MS)
    expect(fake.server.cards.find((card) => card.key === 'gn_s')!.label).toBe('Payment')
    fake.status({ gn_b: 'done' })
    center = await open(fake)
    expect(center.subflowMenu('f1', 'gn_s')).toEqual({ rename: true, remove: false })
    expect(center.removeNode('f1', 'gn_s')).toBe(false)
  })
})

describe('Center session: the arrows inside a subflow', () => {
  const inner = (fake: ReturnType<typeof subflowEditServer>) => fake.drawn().arrows.filter((arrow) => !/gn_[rsz]/.test(arrow))

  it('puts the first card between the start and the end, and leaves the next one unconnected', async () => {
    const fake = subflowEditServer({ empty: true })
    const center = await open(fake, true)
    center.dropOnCanvas('f1', { getData: () => '' }, 100, 100)
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_in>new', 'new>gn_out'])
    center.dropOnCanvas('f1', { getData: () => '' }, 300, 100)
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toHaveLength(2)
  })

  it('leads a new last card to the end, in one undo entry with the edit that made it last', async () => {
    const fake = subflowEditServer()
    const center = await open(fake, true)
    const start = inner(fake)
    center.removeEdge('f1', 'ge_in1')
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_b>gn_out', 'gn_c>gn_out', 'gn_in>gn_b'])
    center.undoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(start)
    center.redoEdit('f1')
    await clock.advance(DRAIN_MS)
    expect(center.connectNodes('f1', 'gn_b', 'gn_c')).toBe(true)
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_b>gn_c', 'gn_c>gn_out', 'gn_in>gn_b'])
    // The card before a removed last one is the last one now.
    center.removeNode('f1', 'gn_c')
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_b>gn_out', 'gn_in>gn_b'])
  })

  it('never joins again the arrow to the end a person cut', async () => {
    const fake = subflowEditServer()
    const center = await open(fake, true)
    for (const cut of ['ge_in2', 'ge_in1']) center.removeEdge('f1', cut)
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_b>gn_out', 'gn_in>gn_b'])
    center.connectNodes('f1', 'gn_b', 'gn_c')
    await clock.advance(DRAIN_MS)
    expect(inner(fake)).toEqual(['gn_b>gn_c', 'gn_in>gn_b'])
  })
})

describe('Center session: running a subflow', () => {
  it('sends the open subflow, and nothing from the main Canvas', async () => {
    const fake = subflowEditServer()
    fake.status({ gn_a: 'done' })
    const center = await open(fake)
    await center.runFlow('f1', 'all')
    center.openCanvas('f1', 'gn_s')
    await clock.advance(DRAIN_MS)
    expect(center.activeRunShut.value).toBe(false)
    await center.runFlow('f1', 'next')
    expect(fake.server.calls).toEqual([['run', 'full', null], ['run', 'step', 'gn_s']])
  })

  const shut = async (change: (fake: ReturnType<typeof subflowEditServer>) => void, empty = false) => {
    const fake = subflowEditServer({ empty })
    fake.status({ gn_a: 'done' })
    change(fake)
    const center = await open(fake, true)
    return [center.activeRunShut.value, await center.runFlow('f1', 'all'), fake.server.calls.length]
  }
  const closed = [true, false, 0]
  const without = (...keys: string[]) => (fake: ReturnType<typeof subflowEditServer>) => {
    fake.server.arrows = fake.server.arrows.filter((arrow) => !keys.includes(arrow.key))
  }

  it('is shut while a main card before it is not done, it follows no requirement, or no card inside is left', async () => {
    expect(await shut((fake) => fake.status({}))).toEqual(closed)
    expect(await shut(without('ge_ra'))).toEqual(closed)
    expect(await shut((fake) => fake.status({ gn_a: 'done', gn_b: 'done', gn_c: 'done', gn_out: 'done' }))).toEqual(closed)
    expect(await shut(() => {}, true)).toEqual(closed)
  })

  it('counts only the cards on a way from the start to the end', async () => {
    expect(await shut(without('ge_in2'))).toEqual(closed)
    expect(await shut(without('ge_in0'))).toEqual(closed)
    // A waiting card that leads in but is not on the way holds nothing back.
    const [isShut] = await shut((fake) => {
      fake.server.cards.push({ ...fake.server.cards.find((card) => card.key === 'gn_b')!, key: 'gn_x', label: 'gn_x' })
      fake.server.arrows.push({ key: 'ge_xb', source: 'gn_x', target: 'gn_b' })
    })
    expect(isShut).toBe(false)
  })
})
