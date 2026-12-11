import { beforeEach, describe, expect, it } from 'vitest'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { httpError } from '@testkit/network/httpErrors'
import { mountDeployActions, startDeployServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployScreen'
import { deployStatusBody, deployTarget, type DeployServer } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployServer'
import { settle } from '@testkit/time/settle'

let server: DeployServer

beforeEach(() => {
  server = startDeployServer()
})

describe('WorkPlanActions buttons', () => {
  it('draws two small secondary icon buttons with no text label and the name in the tooltip and the label', async () => {
    const screen = await mountDeployActions()
    for (const button of [screen.deployButton(), screen.redeployButton()]) {
      expect(button.classes()).toEqual(expect.arrayContaining(['ui-icon-btn', 'ui-icon-btn--sm', 'ui-icon-btn--secondary']))
      expect(button.text()).not.toMatch(/[가-힣]/)
    }
    expect(screen.deployButton().attributes('title')).toBe('전개')
    expect(screen.deployButton().attributes('aria-label')).toBe('전개')
    expect(screen.deployButton().attributes('disabled')).toBeUndefined()
    expect(screen.redeployButton().attributes('title')).toBe('재전개 — 아직 전개되지 않았습니다')
    expect(screen.redeployButton().attributes('aria-haspopup')).toBe('menu')
    expect(screen.redeployButton().attributes('disabled')).toBeDefined()
    expect(server.statusReads()).toHaveLength(1)
  })

  it.each<[string, Partial<InspectorTarget>, Record<string, unknown> | 'fail' | null, string]>([
    ['no document', { docId: null }, null, '작업계획 문서가 없습니다'],
    ['readOnly (revision)', { readOnly: 'revision' }, null, '이전 버전을 보는 중입니다'],
    ['editLock', { editLock: 'run' }, null, '실행 중이라 전개할 수 없습니다'],
    ['a Flow owned by the first version', {}, deployStatusBody({ ownership: 'v01', deployable: false, reason: 'flow_owned_by_v01' }), 'v0.1이 진행하는 흐름입니다'],
    ['a conflicting Flow', { readOnly: 'conflict', ownership: 'conflict' }, null, '담당이 겹친 흐름입니다'],
    ['a plan that cannot be edited', {}, deployStatusBody({ deployable: false, reason: 'wp_not_editable' }), '편집할 수 없는 작업계획입니다'],
    ['the status read failed', {}, 'fail', '전개 상태를 읽지 못했습니다'],
  ])('turns both buttons off with the reason of %s in the tooltip', async (_name, over, answer, reason) => {
    if (answer === 'fail') server.failStatusReads()
    else if (answer) server.status = answer
    const screen = await mountDeployActions(deployTarget(over))
    expect(screen.deployButton().attributes('disabled')).toBeDefined()
    expect(screen.redeployButton().attributes('disabled')).toBeDefined()
    expect(screen.deployButton().attributes('title')).toBe(`전개 — ${reason}`)
    expect(screen.redeployButton().attributes('title')).toBe(`재전개 — ${reason}`)
  })

  it('opens the redeploy menu with its two items, each with its own state and tooltip', async () => {
    server.status = deployStatusBody({ deployed_count: 2, target_count: 0, modes: { first: false, add: false, cleanup: true } })
    const screen = await mountDeployActions()
    expect(screen.deployButton().attributes('disabled')).toBeDefined()
    expect(screen.deployButton().attributes('title')).toBe('전개 — 이미 전개되었습니다')
    await screen.openMenu()
    const items = screen.menuItems()
    expect(items.map((item) => [item.dataset.test, item.textContent?.trim(), item.disabled, item.title])).toEqual([
      ['work-plan-redeploy-add', '추가분 전개', true, '추가분 전개 — 전개할 대상이 없습니다'],
      ['work-plan-redeploy-cleanup', '정리 포함 재전개', false, '정리 포함 재전개'],
    ])
    expect(items.every((item) => item.classList.contains('inspector-header-menu-item'))).toBe(true)
  })

  it.each([
    ['a deploy', false],
    ['a refusal', true],
  ])('turns every action off with the status failure when the status read again fails after %s', async (_name, refuse) => {
    server.status = deployStatusBody({ deployed_count: 1, target_count: 2, modes: { first: false, add: true, cleanup: true } })
    if (refuse) server.executeReply = () => httpError(409, { ok: false, code: 'draft_version_conflict', message: 'm' })
    const screen = await mountDeployActions()
    expect(screen.redeployButton().attributes('disabled')).toBeUndefined()
    await screen.openMenu()
    expect(screen.menuItem('add')!.disabled).toBe(false)
    expect(screen.menuItem('cleanup')!.disabled).toBe(false)
    // The first read succeeded; the one after the deploy fails.
    server.failStatusReads()
    await screen.pickItem('add')
    expect(server.executions()).toHaveLength(1)
    expect(server.statusReads()).toHaveLength(2)
    for (const [button, name] of [[screen.deployButton(), '전개'], [screen.redeployButton(), '재전개']] as const) {
      expect(button.attributes('disabled')).toBeDefined()
      expect(button.attributes('title')).toBe(`${name} — 전개 상태를 읽지 못했습니다`)
    }
    // The menu cannot open on a disabled trigger, and a click on the disabled "[Deploy]" sends nothing.
    await screen.openMenu()
    expect(screen.menuItems()).toEqual([])
    await screen.pressDeploy()
    await settle()
    expect(server.previews()).toHaveLength(1)
  })
})
