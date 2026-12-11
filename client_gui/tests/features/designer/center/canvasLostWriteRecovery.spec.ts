import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { CANVAS_CLIENT_ID } from '@/features/project/flowCanvasApi'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { runDueSaves } from '@testkit/seed/features/designer/center/canvasSelectionFixtures'
import {
  LOST_WRITE_FLOW,
  createLostWriteServer,
  dataTransfer,
  openLostWriteFlow,
  screenOf,
  storedOf,
  type LostWriteServer,
} from '@testkit/seed/features/designer/center/canvasLostWriteServer'

const FLOW = LOST_WRITE_FLOW

let server: LostWriteServer
let clock: FakeClock
const sessions: DesignerCenterSession[] = []

beforeEach(() => {
  server = createLostWriteServer()
  clock = fakeClock()
})

afterEach(() => {
  while (sessions.length) sessions.pop()!.dispose()
})

describe('cards stay on screen after Canvas writes that lost their answer', () => {
  it('empty Flow: the first card save is lost, a title event arrives first, then the late commit shows the card', async () => {
    // A just created Flow gets no screen-side seed card (the server makes it). The first card a person drops on an
    // empty Flow takes the same path, so its first draft save gets no answer.
    const { center, deliver } = await openLostWriteFlow(server, { draftVersion: 0, cards: [], edges: [] })
    sessions.push(center)
    server.draftModes.push('lost')
    expect(center.dropOnCanvas(FLOW, dataTransfer('task', '구현'), 0, 0)).toBe(true)
    await runDueSaves(clock)
    // the re-read after the failed save: not committed yet, so the card is gone from the screen
    expect(screenOf(center).cards).toEqual([])
    expect(server.pendingCount()).toBe(1)

    // an own event of something else comes first and must not use up the recovery
    expect(deliver({ flow_id: FLOW, reason: 'title', node_keys: ['gn_x'], draft_version: null, origin_client_id: CANVAS_CLIENT_ID })).toBeNull()
    // the late commit is read again
    expect(deliver(server.commit())).toBe(FLOW)
    await runDueSaves(clock)
    expect(screenOf(center)).toEqual(storedOf(server))
    expect(screenOf(center).cards.map((card) => [card.id, card.title])).toEqual([['gn_1', '구현']])
  })

  it('existing Flow: a lost move and a lost card add, the move commit arrives first, then the draft commit', async () => {
    const { center, deliver } = await openLostWriteFlow(server, {
      draftVersion: 1,
      cards: [{ key: 'gn_r', title: '요구사항', docType: 'R', palette: null, x: 0, y: 0 }],
      edges: [],
    })
    sessions.push(center)
    expect(screenOf(center).cards).toEqual([{ id: 'gn_r', title: '요구사항', x: 0, y: 0 }])

    server.layoutModes.push('lost')
    center.moveNode(FLOW, 'gn_r', 300, 200)
    await runDueSaves(clock)
    server.draftModes.push('lost')
    expect(center.dropOnCanvas(FLOW, dataTransfer('task', '구현'), 600, 320)).toBe(true)
    await runDueSaves(clock)
    expect(server.pendingCount()).toBe(2)
    // what the screen shows after the failed saves: the server state before either write
    expect(screenOf(center).cards).toEqual([{ id: 'gn_r', title: '요구사항', x: 0, y: 0 }])

    // the layout commit first: read again, while the draft is still not stored
    expect(deliver(server.commit())).toBe(FLOW)
    await runDueSaves(clock)
    expect(screenOf(center).cards).toEqual([{ id: 'gn_r', title: '요구사항', x: 300, y: 200 }])

    // the draft commit after it is still read
    expect(deliver(server.commit())).toBe(FLOW)
    await runDueSaves(clock)
    expect(screenOf(center)).toEqual(storedOf(server))
    expect(screenOf(center).cards).toEqual([
      { id: 'gn_1', title: '구현', x: 260, y: 0 },
      { id: 'gn_r', title: '요구사항', x: 300, y: 200 },
    ])

    // nothing is left waiting: a later answered save's own event is dropped again (applied from its answer)
    center.moveNode(FLOW, 'gn_1', 500, 40)
    await runDueSaves(clock)
    expect(deliver(server.events.at(-1)!)).toBeNull()
    expect(screenOf(center)).toEqual(storedOf(server))
  })
})
