import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  checkField,
  checkTargetServer,
  control,
  expectLastWrite,
  mergeEntry,
  mountCheck,
  optionNames,
  refresh,
  refusalReply,
  reread,
  selected,
  UNCHECKED,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'
import { settle } from '@testkit/time/settle'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const show = () => mountCheck(() => server.target)

const TARGET_STATE = '[data-test="check-settings-target-state"]'
const TARGET_DISPLAY = '[data-test="check-settings-target-display"]'
const TARGET_ERROR = '[data-test="check-settings-target-error"]'

describe('check card merge target choice', () => {
  it('reads inherited names without PATCH; explicit selection survives GET; the default branch is picked from the list like any branch', async () => {
    const { w, context } = await show()
    expect(optionNames(w)).toEqual(server.raw.merge_target_options)
    expect(optionNames(w)).not.toContain('origin')
    expect(optionNames(w)).not.toContain('—')
    expect(selected(w)).toBe('feature/v0.2.0')
    expect(server.writes()).toEqual([])
    expect(w.find('[data-test="check-settings-default"]').exists()).toBe(false)
    expect(w.text()).not.toContain('기본값 사용')
    await control(w).setValue('release/local')
    await settle()
    expectLastWrite(server, { field: 'merge_target_branch', value: 'release/local', expected_settings_version: 6 })
    server.raw.default_target_branch = 'main'
    server.targets('release/local')
    await reread(context)
    expect(selected(w)).toBe('release/local')
    await control(w).setValue('main')
    await settle()
    expectLastWrite(server, { field: 'merge_target_branch', value: 'main', expected_settings_version: 7 })
    expect(selected(w)).toBe('main')
    expect(server.writes()).toHaveLength(2)
  })

  it('choosing the work base explicitly stores its name and keeps it after the default changes', async () => {
    const { w, context } = await show()
    await control(w).setValue('feature/v0.2.0')
    await settle()
    expectLastWrite(server, { field: 'merge_target_branch', value: 'feature/v0.2.0', expected_settings_version: 6 })
    server.raw.default_target_branch = 'main'
    server.targets('feature/v0.2.0')
    await reread(context)
    expect(selected(w)).toBe('feature/v0.2.0')
  })

  it.each(['commit', 'hold'])('keeps target settings untouched and disables selection in %s', async (mode) => {
    server.raw.fields.merge_mode = checkField(mode, true)
    server.raw.fields.merge_target_branch = checkField('release/local', true)
    server.targets('release/local')
    const { w } = await show()
    expect(selected(w)).toBe('release/local')
    expect(control(w).attributes('disabled')).toBeDefined()
    expect(server.writes()).toEqual([])
  })

  it('restores the saved selection on refusal, shows the control error and refreshes target state', async () => {
    server.raw.fields.merge_target_branch = checkField('main', true)
    server.targets('main')
    const { w } = await show()
    server.queueWrite(() => refusalReply('merge_target_busy'))
    await control(w).setValue('release/local')
    await settle()
    expect(selected(w)).toBe('main')
    expect(server.raw.settings_version).toBe(6)
    expect(w.get(TARGET_ERROR).text()).toBe('대상 사용 중')
    expect(server.reads()).toHaveLength(2)
  })

  it('retains an unavailable stored name as a control display without adding an option', async () => {
    server.raw.fields.merge_target_branch = checkField('gone', true)
    server.raw.merge_target_options = []
    server.targets('gone')
    server.raw.merge_target_state.current.error = 'merge_target_not_found'
    const { w } = await show()
    expect(optionNames(w)).toEqual([])
    expect(w.get(TARGET_DISPLAY).text()).toBe('gone')
    expect(w.get(TARGET_ERROR).text()).toBe('대상 없음')
    expect(w.find('[data-test="check-settings-default"]').exists()).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it('shows an unavailable default by its branch name with its own short error while valid candidates remain selectable', async () => {
    server.raw.merge_target_options = ['main', 'release/local']
    server.targets(null)
    server.raw.merge_target_state.default.error = 'merge_target_busy'
    const { w } = await show()
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect(w.get(TARGET_DISPLAY).text()).toBe('feature/v0.2.0')
    expect(w.get(TARGET_ERROR).text()).toBe('대상 사용 중')
    expect(w.find(TARGET_STATE).exists()).toBe(false)
    expect(w.text()).not.toContain('대상 사용 불가')
    expect(server.writes()).toEqual([])
  })

  it('a Git refusal of the whole lookup keeps the default name and shows one short line', async () => {
    server.raw.default_target_branch = 'main'
    server.raw.merge_target_options = []
    const refused = mergeEntry('main', { error: 'gate_git_unavailable', unmerge_supported: null, warnings: [] })
    server.raw.merge_target_state = { status: 'git_unavailable', code: 'gate_git_unavailable', reason: 'git_disabled', current: refused, default: refused }
    const { w } = await show()
    expect(w.get(TARGET_DISPLAY).text()).toBe('main')
    expect(w.find('[data-test="check-settings-default"]').exists()).toBe(false)
    expect(w.findAll('[role="status"], [role="alert"]').map((e) => e.text())).toEqual(['Git 사용 불가'])
    expect(w.text()).not.toContain('대상 사용 불가')
  })

  it('distinguishes an empty candidate list from a lookup failure', async () => {
    server.raw.merge_target_options = []
    server.targets(null)
    const { w } = await show()
    expect(w.get(TARGET_STATE).text()).toBe('선택 가능한 대상 없음')
    expect(control(w).attributes('disabled')).toBeDefined()
    expect(w.find('[data-test="check-settings-refresh"]').exists()).toBe(false)
    expect(server.writes()).toEqual([])
  })

  it.each(['failed', 'timeout', 'git_unavailable'].flatMap((status) => [false, true].map((stored) => ({ status, stored }))))('retains the target name without a control error on $status (stored=$stored)', async ({ status, stored }) => {
    const name = stored ? 'release/local' : server.raw.default_target_branch
    server.raw.fields.merge_target_branch = checkField(stored ? name : null, stored)
    server.raw.merge_target_options = []
    server.raw.merge_target_state = { status, current: mergeEntry(name, UNCHECKED), default: mergeEntry(server.raw.default_target_branch, UNCHECKED) }
    const before = structuredClone(server.raw.fields)
    const { w } = await show()
    const box = control(w)
    expect(w.get(TARGET_STATE).text()).toBe(status === 'git_unavailable' ? 'Git 사용 불가' : status === 'timeout' ? '대상 조회 시간 초과' : '대상 조회 실패')
    expect(box.attributes('aria-invalid')).toBe('false')
    expect(box.classes()).not.toContain('is-invalid')
    expect(w.find(TARGET_ERROR).exists()).toBe(false)
    if (status === 'git_unavailable') {
      expect(box.attributes('disabled')).toBeDefined()
      expect(w.get(TARGET_DISPLAY).text()).toBe(name)
      expect(optionNames(w)).toEqual([])
    } else {
      const names = [...new Set([stored ? name : null, server.raw.default_target_branch].filter((n): n is string => !!n))]
      expect(box.attributes('disabled')).toBeUndefined()
      expect(optionNames(w)).toEqual(names.map((n) => `${n} (미검증)`))
      expect(selected(w)).toBe(name)
      expect(w.find(TARGET_DISPLAY).exists()).toBe(false)
      expect(refresh(w).attributes('disabled')).toBeUndefined()
      await refresh(w).trigger('click')
      await settle()
      expect(server.reads().map((request) => request.query)).toContainEqual({ refresh_merge_targets: 'true' })
      expect(selected(w)).toBe(name)
      expect(w.find(TARGET_ERROR).exists()).toBe(false)
    }
    expect(server.raw.fields).toEqual(before)
    expect(server.raw.settings_version).toBe(6)
    expect(server.writes()).toEqual([])
  })

  it('keeps the refresh icon accessible and spinning until the refreshed read finishes', async () => {
    server.raw.merge_target_options = []
    server.raw.merge_target_state = { status: 'timeout', code: 'merge_target_options_timeout', reason: 'budget', current: mergeEntry('main', { checked: false }), default: mergeEntry('main', { checked: false }) }
    const { w } = await show()
    const button = refresh(w)
    expect(button.element.tagName).toBe('BUTTON')
    expect(button.text()).toBe('')
    expect(button.attributes('aria-label')).toBe('새로 조회')
    expect(button.attributes('title')).toBe('새로 조회')
    const help = w.get(TARGET_STATE)
    expect(help.attributes('role')).toBe('status')
    expect(help.element.parentElement).toBe(w.get('.inspector-check-settings-target-wrap').element)
    expect(w.get('.inspector-check-settings-target-control').find(TARGET_STATE).exists()).toBe(false)
    const answer = apiFake.hold()
    server.queueRead(() => answer.reply)
    await button.trigger('click')
    await settle()
    expect(server.reads().map((request) => request.query)).toContainEqual({ refresh_merge_targets: 'true' })
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.attributes('aria-busy')).toBe('true')
    expect(button.get('svg').classes()).toContain('is-spinning')
    const count = server.reads().length
    await button.trigger('click')
    await settle()
    expect(server.reads()).toHaveLength(count)
    server.raw.merge_target_options = ['main', 'release/local']
    server.targets('main')
    answer.release(apiFake.ok(structuredClone(server.raw)))
    await settle()
    expect(w.find(TARGET_STATE).exists()).toBe(false)
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect(w.find('[data-test="check-settings-refresh"]').exists()).toBe(false)
  })

  it('places target errors under the Select, outside the overlay coordinate box', async () => {
    server.raw.fields.merge_target_branch = checkField('missing', true)
    server.raw.merge_target_state = { status: 'ok', current: mergeEntry('missing', { error: 'merge_target_not_found' }), default: mergeEntry(server.raw.default_target_branch) }
    const { w } = await show()
    const error = w.get(TARGET_ERROR)
    expect(error.attributes('role')).toBe('alert')
    expect(error.classes()).toContain('inspector-check-settings-target-help')
    expect(error.element.parentElement).toBe(w.get('.inspector-check-settings-target-wrap').element)
    expect(w.get(TARGET_DISPLAY).element.parentElement).toBe(w.get('.inspector-check-settings-target-control').element)
    await control(w).setValue('main')
    await settle()
    expect(w.find(TARGET_ERROR).exists()).toBe(false)
  })
})
