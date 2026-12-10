import { describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  ACTIVITY_ROUTE,
  DOCUMENT_ROUTE,
  FLOW,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  TARGET_R,
  confirmButtons,
  mountSwitch,
  rootOn,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const RUNNING = 'AI 실행 중이라 바꿀 수 없습니다.'
const DISPOSED = '폐기된 그룹이라 바꿀 수 없습니다.'
const AVAILABLE = '종류 전환: 그룹의 첫 실행 전까지'

describe('guards and events', () => {
  it('shows a disposed group disabled with its reason and sends nothing', async () => {
    const server = kindSwitchServer()
    server.docs.get(ROOT_R)!.disposed = true
    const screen = await mountSwitch()
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    expect(screen.openButton().attributes('title')).toBe(DISPOSED)
    expect(screen.line().exists()).toBe(false)
    await screen.openButton().trigger('click')
    await settle(2)
    expect(confirmButtons()).toEqual([])
    expect(server.converts()).toEqual([])
  })

  it('disables the switch during an AI run of the Flow and enables it when ai_invoke_finished names the Flow', async () => {
    const clock = fakeClock()
    const server = kindSwitchServer()
    server.running = true
    const screen = await mountSwitch()
    screen.frames.open()
    expect(screen.openButton().attributes('title')).toBe(RUNNING)

    server.running = false
    screen.frames.emit('ai_invoke_finished', { groupId: 'flowgate.v02.9999' })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(screen.openButton().attributes('title')).toBe(RUNNING)

    screen.frames.emit('ai_invoke_finished', { groupId: FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(screen.openButton().attributes('title')).toBe(AVAILABLE)
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
  })

  it('reads the state again after a document event of the root, and sees the group disposed meanwhile', async () => {
    const clock = fakeClock()
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    screen.frames.open()
    server.docs.get(ROOT_R)!.disposed = true
    screen.frames.emit('document_explorer_refresh', { docId: ROOT_R, groupId: FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(screen.openButton().attributes('title')).toBe(DISPOSED)
  })

  it('does not block when the guard reads get no answer: the server refuses in the same states', async () => {
    kindSwitchServer()
    apiFake.on(DOCUMENT_ROUTE, serverError())
    apiFake.on(ACTIVITY_ROUTE, serverError())
    const screen = await mountSwitch()
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
  })

  it('shows the revision view of an unassigned Flow disabled with the read-only reason', async () => {
    kindSwitchServer()
    const screen = await mountSwitch({ ...TARGET_R, viewMode: 'revision', readOnly: 'revision' })
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    expect(screen.openButton().attributes('title')).toBe('Graph revision 보기에서는 바꿀 수 없습니다. draft 보기로 옮기세요.')
  })

  it.each([
    ['sequence', targetOf(rootOn({ ownership: 'v01', viewMode: null }))],
    ['graph', targetOf(rootOn({ ownership: 'graph', viewMode: 'draft' }))],
    ['conflict', { ...TARGET_R, ownership: 'conflict', readOnly: 'conflict' as const }],
  ])('draws nothing when mounted directly on a %s root', async (_label, target) => {
    kindSwitchServer()
    const screen = await mountSwitch(target)
    expect(screen.find('inspector-kind-switch').exists()).toBe(false)
  })
})
