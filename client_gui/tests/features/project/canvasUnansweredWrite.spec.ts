import { beforeEach, describe, expect, it } from 'vitest'
import { DEFAULT_TIMEOUT_MS } from '@shared/apiTimeouts'
import { CANVAS_CLIENT_ID, saveFlowCanvasLayout, unansweredCanvasWrites } from '@/features/project/flowCanvasApi'
import { changedFlowOf } from '@/features/project/flowCanvasEvents'
import { saveFlowGraphDraft } from '@/features/project/flowGraphApi'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const DRAFT_ROUTE = 'PUT /api/v1/flows/:flow/graph/draft'
const LAYOUT_ROUTE = 'PUT /api/v1/flows/:flow/canvas/layout'

let clock: FakeClock
let flowNo = 0
let F = ''

const event = (flowId: string, payload: Record<string, unknown>, origin: string | null = CANVAS_CLIENT_ID) =>
  JSON.stringify({ type: 'graph_canvas_changed', payload: { flow_id: flowId, origin_client_id: origin, draft_version: null, node_keys: [], ...payload } })
const ownDraft = (flowId: string, version: number) => event(flowId, { reason: 'draft', draft_version: version })
const ownLayout = (flowId: string, keys: string[]) => event(flowId, { reason: 'layout', node_keys: keys })
const ownTitle = (flowId: string, key: string) => event(flowId, { reason: 'title', node_keys: [key] })
const draft = (version: number) => ({
  draftVersion: version,
  nodes: [{ nodeKey: null, clientKey: 'tmp_1', nodeType: 'document', docType: 'R', paletteItemId: null, label: '요구사항', assignee: null }],
  edges: [],
})
const layout = (keys: string[]) => ({ positions: keys.map((nodeKey, i) => ({ nodeKey, x: 100 * i, y: 50 })), viewport: null })

// A write whose reply never comes: the client gives up when its default timeout runs out.
async function lostWrite(route: string, write: () => Promise<unknown>) {
  apiFake.on(route, apiFake.hold().reply)
  apiFake.on('GET /auth/connection-check', apiFake.ok({}))
  const failure = expect(write()).rejects.toThrow()
  await settle()
  await clock.advance(DEFAULT_TIMEOUT_MS)
  await failure
  await restoreConnection(clock)
}

async function lostDraft(flowId: string, base: number) {
  await lostWrite(DRAFT_ROUTE, () => saveFlowGraphDraft(flowId, draft(base) as never))
}

async function lostLayout(flowId: string, keys: string[]) {
  await lostWrite(LAYOUT_ROUTE, () => saveFlowCanvasLayout(flowId, layout(keys)))
}

beforeEach(() => {
  clock = fakeClock()
  flowNo += 1
  F = `f.unanswered.${flowNo}` // every test its own Flow: the record is module state
})

describe('own change events after a Canvas write without an answer', () => {
  it('an own event is dropped as before when every write was answered; another tab is always read', () => {
    expect(changedFlowOf(ownDraft(F, 1))).toBeNull()
    expect(changedFlowOf(event(F, { reason: 'draft', draft_version: 1 }, 'other-tab'))).toBe(F)
  })

  it('a timed-out draft save: exactly its own commit event is read again, once; other Flows unaffected', async () => {
    await lostDraft(F, 0)
    expect(unansweredCanvasWrites(F)).toEqual([{ kind: 'draft', draftVersion: 1 }])
    expect(changedFlowOf(ownDraft('f.other', 1))).toBeNull()
    expect(changedFlowOf(ownDraft(F, 1))).toBe(F)
    expect(changedFlowOf(ownDraft(F, 1))).toBeNull()
    expect(unansweredCanvasWrites(F)).toEqual([])
  })

  it('an own title event first does not use up the lost draft', async () => {
    await lostDraft(F, 0)
    expect(changedFlowOf(ownTitle(F, 'gn_1'))).toBeNull()
    expect(changedFlowOf(ownDraft(F, 1))).toBe(F)
  })

  it('a lost layout and a lost draft: the layout commit first reads once, the later draft commit reads again', async () => {
    await lostLayout(F, ['gn_old'])
    await lostDraft(F, 1)
    expect(changedFlowOf(ownLayout(F, ['gn_old']))).toBe(F) // read: the draft is not committed yet
    expect(unansweredCanvasWrites(F)).toEqual([{ kind: 'draft', draftVersion: 2 }])
    expect(changedFlowOf(ownDraft(F, 2))).toBe(F) // the late draft commit is still shown
    expect(changedFlowOf(ownDraft(F, 2))).toBeNull()
  })

  it('a layout event of other cards, or an older draft version, settles nothing', async () => {
    await lostLayout(F, ['gn_a'])
    await lostDraft(F, 3)
    expect(changedFlowOf(ownLayout(F, ['gn_b']))).toBeNull()
    expect(changedFlowOf(ownDraft(F, 3))).toBeNull() // version 3 was made by an answered save before
    expect(unansweredCanvasWrites(F)).toHaveLength(2)
    expect(changedFlowOf(ownDraft(F, 4))).toBe(F)
    expect(changedFlowOf(ownLayout(F, ['gn_a', 'gn_c']))).toBe(F)
    expect(unansweredCanvasWrites(F)).toEqual([])
  })

  it('two lost saves of the same draft (retry after the re-read): one commit settles both', async () => {
    await lostDraft(F, 0)
    await lostDraft(F, 0)
    expect(unansweredCanvasWrites(F)).toHaveLength(2)
    expect(changedFlowOf(ownDraft(F, 1))).toBe(F)
    expect(unansweredCanvasWrites(F)).toEqual([])
  })

  it('a later answered draft save makes the lost one moot (it can no longer land)', async () => {
    await lostDraft(F, 0)
    apiFake.on(DRAFT_ROUTE, apiFake.ok({ draft_version: 1, key_map: {} }))
    await saveFlowGraphDraft(F, draft(0) as never)
    expect(unansweredCanvasWrites(F)).toEqual([])
    expect(changedFlowOf(ownDraft(F, 1))).toBeNull()
  })

  it('a refused save (the server answered) and a viewport-only layout record nothing', async () => {
    apiFake.on(DRAFT_ROUTE, httpError(409, { error: { code: 'draft_version_conflict', message: 'conflict' } }))
    await expect(saveFlowGraphDraft(F, draft(0) as never)).rejects.toMatchObject({ code: 'draft_version_conflict', status: 409 })
    await lostWrite(LAYOUT_ROUTE, () => saveFlowCanvasLayout(F, { positions: [], viewport: { x: 1, y: 2, zoom: 1 } }))
    expect(unansweredCanvasWrites(F)).toEqual([])
    expect(changedFlowOf(ownDraft(F, 1))).toBeNull()
  })
})
