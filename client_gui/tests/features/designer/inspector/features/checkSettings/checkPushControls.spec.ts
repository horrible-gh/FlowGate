import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { settingsNodeRead } from '@/features/document'
import {
  checkField,
  checkTargetServer,
  expectLastWrite,
  mountCheck,
  optionNames,
  refusalReply,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'
import { settle } from '@testkit/time/settle'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const show = () => mountCheck(() => server.target)

const PUSH_RECHECK = '[data-test="check-settings-push-recheck"]'
const PUSH_CHECK = '[data-test="check-settings-push-check"]'

describe('check card push controls and saves', () => {
  it('shows no unsupported-undo notice, no default button and no standing push explanation', async () => {
    server.raw.fields.push = checkField(true, true)
    const { w } = await show()
    expect(server.raw.merge_target_state.current.unmerge_supported).toBe(false)
    expect(w.text()).not.toContain('병합 취소')
    expect(w.text()).not.toContain('기본값 사용')
    expect(w.find('[data-test="check-settings-push-create"]').exists()).toBe(false)
    expect(w.text()).not.toContain('없는 원격 브랜치는 새로 생성')
    expect(optionNames(w)).toEqual(server.raw.merge_target_options)
  })

  it('re-saves push=true with the current version and replaces all fields only after the full response', async () => {
    server.raw.fields.push = checkField(true, true)
    server.raw.push_remote_check_required = true
    const { w, context } = await show()
    const answer = apiFake.hold()
    server.queueWrite(() => answer.reply)
    await w.get(PUSH_RECHECK).trigger('click')
    await settle()
    expectLastWrite(server, { field: 'push', value: true, expected_settings_version: 6 })
    expect(w.find(PUSH_CHECK).exists()).toBe(true)
    server.raw.fields.merge_target = checkField('origin', true)
    server.raw.fields.keep_branch = checkField(true, true)
    server.raw.push_remote_check_required = false
    server.raw.settings_version = 7
    answer.release(apiFake.ok(structuredClone(server.raw)))
    await settle()
    expect(w.find(PUSH_CHECK).exists()).toBe(false)
    expect(w.get('[data-test="check-settings-keep-branch"]').attributes('aria-checked')).toBe('true')
    expect(context.value!.settings.value?.settingsVersion).toBe(7)
    expect(server.decisions()).toEqual([])
  })

  it('shows push ON at once as saving, never as saved before the answer, and restores OFF after a refusal', async () => {
    const { w } = await show()
    const answer = apiFake.hold()
    server.queueWrite(() => answer.reply)
    await w.get('[data-test="check-settings-push"]').trigger('click')
    await settle()
    expect(w.get('[data-test="check-settings-push"]').attributes('aria-checked')).toBe('true')
    expect(w.get('[data-field-state="saving"][data-mark-field="push"]').exists()).toBe(true)
    expect(w.find('[data-field-state="saved"]').exists()).toBe(false)
    answer.release(refusalReply('gate_settings_invalid', 'origin_not_configured'))
    await settle()
    expect(w.get('[data-test="check-settings-push"]').attributes('aria-checked')).toBe('false')
    expect(w.get('[data-field="push"]').attributes('title')).toContain('원격 반영 사용 불가')
  })

  it('preserves every value and version on legacy conflict and never auto-approves', async () => {
    server.raw.fields.push = checkField(true, true)
    server.raw.push_remote_check_required = true
    const { w, context } = await show()
    const before = structuredClone(context.value!.settings.value)
    server.queueWrite(() => refusalReply('gate_settings_invalid', 'legacy_merge_target_conflict'))
    await w.get(PUSH_RECHECK).trigger('click')
    await settle()
    expect(context.value!.settings.value).toEqual(before)
    expect(w.get('[data-field="push"]').attributes('title')).toContain('과거 설정 확인 필요')
    expect(server.decisions()).toEqual([])
  })

  it('routes approval push_requires_origin to the same correction control without re-approval', async () => {
    server.raw.fields.push = checkField(true, true)
    const { w, context } = await show()
    server.queueDecision(() => refusalReply('gate_settings_invalid', 'push_requires_origin'))
    expect(await context.value!.decide('confirm')).toBe(false)
    await settle()
    expect(w.get(PUSH_CHECK).text()).toBe('원격 반영 설정 확인 필요')
    await w.get(PUSH_RECHECK).trigger('click')
    await settle()
    expectLastWrite(server, { field: 'push', value: true, expected_settings_version: 6 })
    expect(server.decisions()).toHaveLength(1)
    expect(w.find(PUSH_CHECK).exists()).toBe(false)
  })

  it('keeps extended GET/PATCH facts and sends refresh only on explicit request', async () => {
    const mapped = await settingsNodeRead(server.target.flowId, server.target.nodeId)
    expect(mapped).toMatchObject({
      mergeTargetOptions: server.raw.merge_target_options,
      defaultTargetBranch: server.raw.default_target_branch,
      mergeTargetState: server.raw.merge_target_state,
      pushRemoteCheckRequired: false,
      settingsVersion: 6,
    })
    expect(server.reads().at(-1)?.query).toEqual({})
    await settingsNodeRead(server.target.flowId, server.target.nodeId, true)
    expect(server.reads().at(-1)?.query).toEqual({ refresh_merge_targets: 'true' })
  })

  it('keeps the two switches as Toggles, in order, to the right of the target in its row', async () => {
    server.raw.fields.push = checkField(true, true)
    const { w } = await show()
    const git = w.get('[data-test="check-settings-git"]')
    expect(git.classes()).toContain('inspector-check-settings-git')
    const targetRow = w.get('[data-test="check-settings-target"]').element.closest('[data-test="inspector-control-row"]')!
    expect(targetRow.getAttribute('data-label')).toBe('병합 대상')
    const switches = w.get('[data-test="check-settings-switches"]')
    expect(switches.element.closest('[data-test="inspector-control-row"]')).toBe(targetRow)
    // The target area comes first, then the switch pairs (apply to remote, keep branch) with their own labels.
    const value = targetRow.querySelector('.inspector-control-value')!
    expect([...value.children].map((el) => el.className)).toEqual(['inspector-check-settings-target-group', 'inspector-check-settings-switches'])
    expect(switches.findAll('.inspector-check-settings-toggle').map((label) => label.text())).toEqual(['원격 반영', '브랜치 보관'])
    const toggles = switches.findAll('[role="switch"]')
    expect(toggles.map((t) => t.attributes('data-test'))).toEqual(['check-settings-push', 'check-settings-keep-branch'])
    expect(toggles.every((t) => t.classes().includes('ui-toggle'))).toBe(true)
    expect(toggles.map((t) => t.attributes('aria-checked'))).toEqual(['true', 'false'])
    await toggles[1].trigger('click')
    await settle()
    expectLastWrite(server, { field: 'keep_branch', value: true, expected_settings_version: 6 })
    expect(w.get('[data-test="check-settings-keep-branch"]').attributes('aria-checked')).toBe('true')
  })
})
