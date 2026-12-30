import { describe, expect, it } from 'vitest'
import { httpError } from '@testkit/network/httpErrors'
import { START_KEY, UNREAD_PREVIOUS, kindSwitchCanvasServer } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchCanvasServer'
import { openKindSwitchColumn } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchColumn'
import { FLOW, ROOT_B, ROOT_R } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { SWITCH_ID } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { waitUntil } from '@testkit/time/waitUntil'

describe('an unassigned Flow: the switch, the Canvas and the Inspector agree', () => {
  it.each(['R', 'B'] as const)('keeps the chosen kind after a fresh Center session (%s -> other)', async (initial) => {
    const server = kindSwitchCanvasServer()
    server.rootId = initial === 'R' ? ROOT_R : ROOT_B
    const first = await openKindSwitchColumn()
    await first.select(`doc:${server.rootId}`)
    await first.switchKind()
    const savedId = initial === 'R' ? ROOT_B : ROOT_R
    const savedType = initial === 'R' ? 'B' : 'R'
    expect(server.rootId).toBe(savedId)

    // Discard all client session state and read the saved server answer again.
    first.close()
    const fresh = await openKindSwitchColumn()
    expect(fresh.canvasNodes()).toEqual([{ id: `doc:${savedId}`, docType: savedType, docId: savedId }])
    await fresh.select(`doc:${savedId}`)
    expect(fresh.openButton().attributes('data-kind')).toBe(savedType)
    expect(fresh.openButton().text()).toContain(savedType === 'B' ? '버그' : '요구사항')
    expect(server.converts()).toHaveLength(1)
  })

  it('switches R -> B -> R, each time reading the Canvas again and leaving the selection empty', async () => {
    const server = kindSwitchCanvasServer()
    // The Canvas says the root superseded a document: the documents tab reads such a document together with its detail,
    // so a read of it is how a read of the common documents detail shows (a plain read of the root carries no mark).
    server.supersedes = [UNREAD_PREVIOUS]
    const column = await openKindSwitchColumn()
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_R}`, docType: 'R', docId: ROOT_R }])
    await column.select(`doc:${ROOT_R}`)
    expect(column.find('designer-inspector-title').text()).toBe('새 요구사항')
    expect(column.openButton().text()).toBe('요구사항 ▾')
    expect(server.canvasReads(FLOW)).toHaveLength(1)

    await column.switchKind()
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    // refresh-flow -> the session read the Canvas again: the root is now the B document.
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_B}`, docType: 'B', docId: ROOT_B }])
    // The old node key is gone: nothing is selected, the Inspector is empty.
    expect(column.center.activeSelection.value).toBeNull()
    expect(column.center.state.views[FLOW].selectedNodeId).toBeNull()
    expect(column.find('designer-inspector-empty').exists()).toBe(true)
    expect(column.find('inspector-kind-switch').exists()).toBe(false)

    // Selecting the Canvas node, the Inspector shows that very document.
    const oldReads = server.documentReads(ROOT_R).length
    await column.select(`doc:${ROOT_B}`)
    expect(column.center.activeSelection.value?.node.document?.docId).toBe(ROOT_B)
    expect(server.documentReads(ROOT_B).some((request) => request.query.include === 'root_conversion')).toBe(true)
    // The card slot leads the document tab; the common documents detail (with the documents it superseded) is not read beneath it.
    expect(server.documentReads(UNREAD_PREVIOUS)).toHaveLength(0)
    expect(server.documentReads(ROOT_R)).toHaveLength(oldReads)
    expect(column.openButton().attributes('data-to')).toBe('R')
    expect(column.openButton().text()).toBe('버그 ▾')

    await column.switchKind()
    expect(server.converts().at(-1)).toEqual({ docId: ROOT_B, newType: 'R', clientId: SWITCH_ID })
    expect(server.canvasReads(FLOW)).toHaveLength(3)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_R}`, docType: 'R', docId: ROOT_R }])
    expect(column.center.activeSelection.value).toBeNull()
    await column.select(`doc:${ROOT_R}`)
    expect(column.openButton().attributes('data-to')).toBe('B')
  })

  it('keeps the selection and the Canvas of a refused switch when the Flow did not move', async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    server.refusal = httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED' } })
    await column.switchKind()
    expect(server.canvasReads(FLOW)).toHaveLength(1)
    expect(column.center.activeSelection.value?.node.id).toBe(`doc:${ROOT_R}`)
    expect(column.line().exists()).toBe(false)
  })

  it('reads the Canvas again after a refusal that keeps the node key (children), keeping the selection with its reason', async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    server.refusal = httpError(409, { detail: 'Cannot convert root type: child documents already reference it.' })
    await column.switchKind()
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    expect(column.canvasNodes()).toEqual([{ id: `doc:${ROOT_R}`, docType: 'R', docId: ROOT_R }])
    expect(column.center.activeSelection.value?.node.id).toBe(`doc:${ROOT_R}`)
    expect(column.line().text()).toBe('이 문서를 가리키는 하위 문서가 있어 전환이 거절되었습니다. Canvas를 다시 읽었습니다.')
  })
})

describe('a confirmed Flow: its start card switches in place', () => {
  it('changes the badge and the card kind only: the same card stays selected and nothing else shows', async () => {
    const server = kindSwitchCanvasServer()
    server.ownership = 'graph'
    const column = await openKindSwitchColumn()
    await column.select(START_KEY)
    expect(column.openButton().text()).toBe('요구사항 ▾')
    await column.switchKind()
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(column.canvasNodes()).toEqual([{ id: START_KEY, docType: 'B', docId: ROOT_B }])
    expect(column.center.activeSelection.value?.node.id).toBe(START_KEY)
    expect(column.openButton().text()).toBe('버그 ▾')
    expect(column.line().exists()).toBe(false)
    expect(column.find('designer-inspector-header').text()).not.toMatch(/\d{4}-[RB]/)

    await column.switchKind()
    expect(column.canvasNodes()).toEqual([{ id: START_KEY, docType: 'R', docId: ROOT_R }])
    expect(column.openButton().text()).toBe('요구사항 ▾')
  })

  it('locks the badge in a past revision view', async () => {
    const server = kindSwitchCanvasServer()
    server.ownership = 'graph'
    server.latestRevisionNo = 2
    const column = await openKindSwitchColumn()
    await column.select(START_KEY)
    expect(column.openButton().text()).toBe('요구사항 🔒')
  })
})

describe('sequence / conflict Flows: the root shows no switch', () => {
  it.each([
    ['v01', `doc:${ROOT_R}`],
    ['conflict', START_KEY],
  ] as const)('shows no switch on the root of a %s Flow', async (ownership, nodeKey) => {
    const server = kindSwitchCanvasServer()
    server.ownership = ownership
    const column = await openKindSwitchColumn()
    expect(column.canvasNodes()).toEqual([{ id: nodeKey, docType: 'R', docId: ROOT_R }])
    await column.select(nodeKey)
    expect(column.center.activeSelection.value?.graph.ownership).toBe(ownership)
    expect(column.find('designer-inspector-title').text()).toBe('새 요구사항')
    expect(column.find('inspector-kind-switch').exists()).toBe(false)
    expect(server.converts()).toEqual([])
  })
})

describe('a stale Canvas: the Flow became a Graph Flow meanwhile', () => {
  it('switches all the same, reads the Canvas again, and the start card has the switch', async () => {
    const server = kindSwitchCanvasServer()
    const column = await openKindSwitchColumn()
    await column.select(`doc:${ROOT_R}`)
    server.ownership = 'graph'
    await column.pickOther()
    await waitUntil(() => server.converts().length === 1)
    expect(server.rootId).toBe(ROOT_B)
    expect(server.canvasReads(FLOW)).toHaveLength(2)
    // The root is now the Graph start Node: the old key is gone, so nothing is selected.
    expect(column.canvasNodes()).toEqual([{ id: START_KEY, docType: 'B', docId: ROOT_B }])
    expect(column.center.activeSelection.value).toBeNull()
    await column.select(START_KEY)
    expect(column.center.activeSelection.value?.graph.ownership).toBe('graph')
    expect(column.openButton().text()).toBe('버그 ▾')
  })
})
