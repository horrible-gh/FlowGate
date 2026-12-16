import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  mountDeployActions,
  mountSwitchableDeployActions,
  startDeployServer,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployScreen'
import {
  deployCardRow,
  deployExecuteBody,
  deployStatusBody,
  deployTarget,
  type DeployServer,
} from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanDeployServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

/** How long the clock runs on after a refusal to show that nothing is sent again by itself. */
const QUIET_MS = 10_000

let server: DeployServer

beforeEach(() => {
  server = startDeployServer()
})

describe('WorkPlanActions deploy', () => {
  it('previews the first deployment at the status revision, then runs it with that baseline, with no dialog, and reads the status again', async () => {
    const screen = await mountDeployActions()
    await screen.pressDeploy()
    expect(server.previews()).toEqual([{ mode: 'first', wp_revision_no: 4 }])
    expect(server.executions()).toEqual([{ mode: 'first', wp_revision_no: 4, plan_digest: 'sha-1', draft_version: 11, base_revision_no: 3, remove_node_keys: [] }])
    expect(screen.dialog()).toBeNull()
    expect(screen.line().text()).toBe('전개했습니다 (추가 2 · 제거 0)')
    expect(server.statusReads()).toHaveLength(2)
  })

  it('runs the additions deployment without a dialog', async () => {
    server.status = deployStatusBody({ deployed_count: 1, target_count: 2 })
    const screen = await mountDeployActions()
    await screen.pickItem('add')
    expect(server.previews()).toEqual([{ mode: 'add', wp_revision_no: 4 }])
    expect(server.executions()).toHaveLength(1)
    expect(server.executions()[0].mode).toBe('add')
    expect(screen.dialog()).toBeNull()
  })

  it('asks once in a small dialog with the remove and keep counts and then runs the baseline and remove list of that preview', async () => {
    server.status = deployStatusBody({ deployed_count: 3, target_count: 1 })
    server.previewReply = () =>
      apiFake.ok(
        server.preview('cleanup', {
          cards: [deployCardRow('c_t1', 'already_deployed'), deployCardRow('c_old', 'remove'), deployCardRow('c_older', 'remove'), deployCardRow('c_keep', 'kept_orphan', { reason: 'has_body' })],
          baseline: { wp_revision_no: 4, plan_digest: 'cleanup-digest', draft_version: 21, base_revision_no: 3, remove_node_keys: ['gn_c_old', 'gn_c_older'] },
        }),
      )
    server.executeReply = () => apiFake.ok(deployExecuteBody('cleanup', { created_node_keys: [], removed_node_keys: ['gn_c_old', 'gn_c_older'], key_map: {} }))
    const screen = await mountDeployActions()
    await screen.pickItem('cleanup')
    expect(server.previews()).toEqual([{ mode: 'cleanup', wp_revision_no: 4 }])
    expect(server.executions()).toEqual([])
    expect(screen.dialog()?.textContent?.trim()).toBe('카드 2개를 지우고 1개는 남깁니다.')
    expect(document.body.querySelectorAll('.ui-modal-surface')).toHaveLength(1)
    expect(document.body.querySelector('.ui-modal-surface')!.classList.contains('ui-modal-surface--sm')).toBe(true)
    await screen.clickDialog('confirm')
    expect(server.previews()).toHaveLength(1)
    expect(server.executions()).toEqual([{ mode: 'cleanup', wp_revision_no: 4, plan_digest: 'cleanup-digest', draft_version: 21, base_revision_no: 3, remove_node_keys: ['gn_c_old', 'gn_c_older'] }])
    expect(screen.dialog()).toBeNull()
    expect(screen.line().text()).toBe('전개했습니다 (추가 0 · 제거 2)')
  })

  it('runs nothing when the cleanup dialog is cancelled', async () => {
    server.status = deployStatusBody({ deployed_count: 1, target_count: 0 })
    const screen = await mountDeployActions()
    await screen.pickItem('cleanup')
    expect(screen.dialog()).not.toBeNull()
    await screen.clickDialog('cancel')
    expect(screen.dialog()).toBeNull()
    expect(server.executions()).toEqual([])
  })

  it('runs nothing and says there is no change on a preview with no change, and shows the first blocker as the line', async () => {
    server.previewReply = () => apiFake.ok(server.preview('first', { writes: false, no_change: true, executable: false, cards: [] }))
    const screen = await mountDeployActions()
    await screen.pressDeploy()
    expect(server.executions()).toEqual([])
    expect(screen.line().text()).toBe('변경 없음')
    server.previewReply = () => apiFake.ok(server.preview('first', { blockers: [{ code: 'wp_card_has_successor', node_key: 'gn_wp', edge_ids: ['e9'] }], executable: false }))
    await screen.pressDeploy()
    expect(server.previews()).toHaveLength(2)
    expect(server.executions()).toEqual([])
    expect(screen.line().text()).toBe('작업계획 카드 뒤에 이미 연결이 있습니다')
    expect(screen.line().attributes('data-kind')).toBe('blocked')
  })

  it.each([
    ['draft_version_conflict', '그래프가 먼저 저장되었습니다. 다시 누르세요'],
    ['deploy_preview_stale', '정리 대상이 늘었습니다. 다시 누르세요'],
    ['wp_changed', '작업계획이 바뀌었습니다. 다시 누르세요'],
  ])('says the %s refusal in the line, sends nothing again by itself, and starts the next click from a new preview', async (code, text) => {
    const clock = fakeClock()
    let refuse = true
    server.executeReply = (body) => (refuse ? httpError(409, { ok: false, code, message: 'm' }) : apiFake.ok(deployExecuteBody(String(body.mode))))
    const screen = await mountDeployActions()
    await screen.pressDeploy()
    expect(screen.line().text()).toBe(text)
    expect(screen.line().attributes('data-kind')).toBe('failure')
    await clock.advance(QUIET_MS)
    await settle()
    expect(server.previews()).toHaveLength(1)
    expect(server.executions()).toHaveLength(1)
    refuse = false
    await screen.pressDeploy()
    expect(server.previews()).toHaveLength(2)
    // The second execution carries the second preview's baseline, not the refused one.
    expect(server.executions().map((body) => [body.plan_digest, body.draft_version])).toEqual([['sha-1', 11], ['sha-2', 12]])
  })

  it('marks both buttons busy while the preview runs, ignores a second click, and shows the refusal line after', async () => {
    const held = apiFake.hold()
    server.previewReply = () => held.reply
    server.executeReply = () => httpError(423, { ok: false, code: 'GROUP_AI_RUN_LOCKED', message: 'm' })
    const screen = await mountDeployActions()
    await screen.pressDeploy()
    expect(screen.deployButton().attributes('aria-busy')).toBe('true')
    expect(screen.redeployButton().attributes('aria-busy')).toBe('true')
    expect(screen.deployButton().attributes('disabled')).toBeDefined()
    await screen.deployButton().trigger('click')
    await settle()
    expect(server.previews()).toHaveLength(1)
    held.release(apiFake.ok(server.preview('first')))
    await settle(3)
    expect(screen.deployButton().attributes('aria-busy')).toBeUndefined()
    expect(server.executions()).toHaveLength(1)
    const reason = screen.line().find('[data-test="inspector-reason"]')
    expect(reason.text()).toBe('AI 실행 중이라 전개하지 못했습니다')
    expect(reason.attributes('data-tone')).toBe('danger')
    // A refusal reads the status again (the counts or the locks may have moved); it does not deploy again.
    expect(server.statusReads()).toHaveLength(2)
  })

  it.each([
    ['another kind of card selected (the header unmounts)', 'swap'],
    ['the Designer closed', 'unmount'],
  ])('runs nothing on the late preview answer when %s while a preview is on its way', async (_name, how) => {
    const held = apiFake.hold()
    server.previewReply = () => held.reply
    const screen = await mountSwitchableDeployActions()
    await screen.pressDeploy()
    expect(server.previews()).toHaveLength(1)
    if (how === 'swap') {
      await screen.wrapper.setProps({ plan: false })
      expect(screen.wrapper.find('[data-test="other-card"]').exists()).toBe(true)
      expect(screen.wrapper.find('[data-test="work-plan-deploy"]').exists()).toBe(false)
    } else {
      screen.wrapper.unmount()
    }
    held.release(apiFake.ok(server.preview('first')))
    await settle(3)
    expect(server.executions()).toEqual([])
    expect(server.statusReads()).toHaveLength(1)
  })

  it('drops the late answer of a deploy when another card is selected while it runs', async () => {
    const held = apiFake.hold()
    server.previewReply = () => held.reply
    const screen = await mountDeployActions()
    await screen.pressDeploy()
    expect(screen.deployButton().attributes('aria-busy')).toBe('true')
    await screen.wrapper.setProps({ target: deployTarget({ docId: 'flowgate.v02.0074.0099-WP' }) })
    held.release(apiFake.ok(server.preview('first')))
    await settle(3)
    expect(server.executions()).toEqual([])
    expect(screen.line().exists()).toBe(false)
  })
})
