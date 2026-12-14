import { createPinia, setActivePinia } from 'pinia'
import { effectScope } from 'vue'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useMobileContext } from '@/app/mobile/mobileContext'
import { useMobileFlowTitles } from '@/app/mobile/useMobileFlowTitles'
import { useProjectStore } from '@/features/project'
import { RECENT_FLOWS_KEY } from '@/features/project/recentStorage'
import { eventSourceFake, type EventSourceFake } from '@testkit/browser/eventSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import { TREE, treeBody } from '@testkit/seed/features/project/storeFixtures'
import { settle } from '@testkit/time/settle'

const ctx = useMobileContext()
const FLOW = 'p.ui.0001'
const openFlow = () => ctx.openFlow({ projectId: 'p', moduleId: 'module:p:ui', flowId: FLOW, flowName: '새 플로우' })
const tree = (...flows: [string, string][]) => apiFake.ok(treeBody(flows.map(([id, label]) => (
  { id, parent_id: 'module:p:ui', node_type: 'group', label }
))))
const named = (groupId: string) => ({
  event_type: 'group_view_refresh', payload: { group_id: groupId, reason: 'first_names' }, project: 'p', group_id: groupId, doc_id: null,
})

let scope: ReturnType<typeof effectScope>
let streams: EventSourceFake

beforeEach(() => {
  setActivePinia(createPinia())
  sessionStorage.setItem('fg_access_token', 'jwt-1')
  streams = eventSourceFake()
  ctx.keepFlowOf(null)
  ctx.showHome()
  scope = effectScope()
})
afterEach(() => {
  scope.stop()
  ctx.keepFlowOf(null)
})

describe('mobile Flow names follow the server', () => {
  it('renames the open Flow and refreshes the tree when the server names it', async () => {
    apiFake.on(TREE, tree([FLOW, '새 플로우']))
    openFlow()
    scope.run(() => useMobileFlowTitles())
    await settle()
    const before = ctx.state.treeRevision

    apiFake.on(TREE, tree([FLOW, '모바일 열린 플로우 표시 불일치']))
    streams.latest().open()
    streams.latest().emit(named(FLOW), { event: 'group_view_refresh' })
    await settle()

    expect(ctx.state.flow?.flowName).toBe('모바일 열린 플로우 표시 불일치')
    expect(ctx.state.treeRevision).toBe(before + 1)
  })

  it('reads the name when a Flow opens with a stale one (a recent entry)', async () => {
    apiFake.on(TREE, tree([FLOW, 'server name']))
    scope.run(() => useMobileFlowTitles())
    openFlow()
    await settle()
    expect(ctx.state.flow?.flowName).toBe('server name')
  })

  it('keeps the open Flow name on another Flow event but still refreshes the tree', async () => {
    apiFake.on(TREE, tree([FLOW, '새 플로우']))
    openFlow()
    scope.run(() => useMobileFlowTitles())
    await settle()
    const reads = apiFake.requests.length
    const before = ctx.state.treeRevision

    apiFake.on(TREE, tree([FLOW, 'must not apply'], ['p.ui.0002', 'other']))
    streams.latest().open()
    streams.latest().emit(named('p.ui.0002'), { event: 'group_view_refresh' })
    await settle()

    expect(ctx.state.flow?.flowName).toBe('새 플로우')
    expect(apiFake.requests).toHaveLength(reads)
    expect(ctx.state.treeRevision).toBe(before + 1)
  })

  // Home 「이어서 하기」 with nothing open (F189 T7): the newest recent entry follows the server name too.
  const recent = (name: string) => localStorage.setItem(RECENT_FLOWS_KEY, JSON.stringify([
    { id: FLOW, name, projectId: 'p', groupId: 'module:p:ui' },
  ]))
  const storedRecentName = () => JSON.parse(localStorage.getItem(RECENT_FLOWS_KEY) ?? '[]')[0]?.name

  it('reads the Home entry name when the app starts with no Flow open', async () => {
    recent('3차')
    apiFake.on(TREE, tree([FLOW, '4차']))
    scope.run(() => useMobileFlowTitles())
    await settle()

    expect(ctx.state.flow).toBeNull()
    expect(useProjectStore().recentFlows[0].name).toBe('4차')
    expect(storedRecentName()).toBe('4차')
  })

  it('renames the Home entry when its Flow is renamed while no Flow is open', async () => {
    recent('3차')
    apiFake.on(TREE, tree([FLOW, '3차']))
    scope.run(() => useMobileFlowTitles())
    await settle()
    expect(useProjectStore().recentFlows[0].name).toBe('3차')

    apiFake.on(TREE, tree([FLOW, '4차']))
    streams.latest().open()
    streams.latest().emit(named(FLOW), { event: 'group_view_refresh' })
    await settle()

    expect(ctx.state.flow).toBeNull()
    expect(useProjectStore().recentFlows[0].name).toBe('4차')
    expect(storedRecentName()).toBe('4차')
  })

  it('does not read the tree for an event of a Flow that is neither open nor recent', async () => {
    recent('3차')
    apiFake.on(TREE, tree([FLOW, '3차']))
    scope.run(() => useMobileFlowTitles())
    await settle()
    const reads = apiFake.requests.length

    streams.latest().open()
    streams.latest().emit(named('p.ui.0002'), { event: 'group_view_refresh' })
    await settle()

    expect(apiFake.requests).toHaveLength(reads)
    expect(useProjectStore().recentFlows[0].name).toBe('3차')
  })

  it('closes its stream when stopped', async () => {
    apiFake.on(TREE, tree([FLOW, '새 플로우']))
    openFlow()
    scope.run(() => useMobileFlowTitles())
    await settle()
    scope.stop()
    expect(streams.connections.every((es) => es.closed)).toBe(true)
  })
})
