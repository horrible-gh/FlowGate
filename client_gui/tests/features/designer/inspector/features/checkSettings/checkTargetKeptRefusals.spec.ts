import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { checkTargetErrorKey } from '@/features/designer/inspector/features/checkSettings/checkSettingsModel'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import {
  CHECK_TARGET_LIST,
  checkField,
  checkTargetServer,
  control,
  expectLastWrite,
  expectNothingKept,
  mergeEntry,
  mountCheck,
  optionNames,
  refresh,
  refusalReply,
  reread,
  selected,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const show = () => mountCheck(() => server.target)
const LIST = CHECK_TARGET_LIST
const TARGET_ERROR = '[data-test="check-settings-target-error"]'
const errorText = (code: string) => i18n.global.t(`gui.inspector.checkSettings.${checkTargetErrorKey(code)}`)

describe('kept merge targets under refusals, conflicts and locks', () => {
  it('a lookup failure from the first read offers no list, shows the saved name and keeps the refresh open', async () => {
    server.raw.fields.merge_target_branch = checkField('release/local', true)
    server.lookupFails('timeout')
    const { w, context } = await show()
    expectNothingKept(server, w, 'release/local')
    expect(context.value!.targetCache.value).toBeNull()
    await refresh(w).trigger('click')
    await settle()
    expect(server.reads().map((request) => request.query)).toContainEqual({ refresh_merge_targets: 'true' })
    expectNothingKept(server, w, 'release/local')
    expect(server.writes()).toEqual([])
  })

  it('a Git refusal of the lookup drops the kept list', async () => {
    const { w, context } = await show()
    const refused = mergeEntry('feature/v0.2.0', { error: 'gate_git_unavailable', unmerge_supported: null, warnings: [] })
    server.raw.merge_target_options = []
    server.raw.merge_target_state = { status: 'git_unavailable', code: 'gate_git_unavailable', reason: 'git_disabled', current: refused, default: refused }
    await reread(context)
    expect(optionNames(w)).toEqual([])
    expect(control(w).attributes('disabled')).toBeDefined()
    server.lookupFails('timeout')
    await reread(context)
    expectNothingKept(server, w, 'feature/v0.2.0')
  })

  it.each([['merge_target_not_found', false], ['merge_target_same_branch', false], ['merge_target_busy', true]] as const)(
    'a %s refusal of a kept name keeps the saved value (kept list stays: %s) and reads the card again',
    async (code, keeps) => {
      const { w, context } = await show()
      server.lookupFails('timeout')
      await reread(context)
      const reads = server.reads().length
      server.queueWrite(() => refusalReply(code))
      await control(w).setValue('release/local')
      await settle()
      expect(server.raw.settings_version).toBe(6)
      expect(server.raw.fields.merge_target_branch).toEqual(checkField(null))
      expect(server.reads()).toHaveLength(reads + 1)
      expect(w.get(TARGET_ERROR).text()).toBe(errorText(code))
      if (keeps) {
        expect(optionNames(w)).toEqual(LIST)
        expect(selected(w)).toBe('feature/v0.2.0')
      } else {
        // The kept list is dropped: only the inherited name, unverified.
        expect(optionNames(w)).toEqual(['feature/v0.2.0 (미검증)'])
        expect(context.value!.targetCache.value).toBeNull()
        expect(selected(w)).toBe('feature/v0.2.0')
      }
    },
  )

  it('a version conflict keeps the kept list and the confirmed value', async () => {
    const { w, context } = await show()
    server.lookupFails('timeout')
    await reread(context)
    server.queueWrite(() => refusalReply('gate_context_changed', 'settings_version'))
    await control(w).setValue('main')
    await settle()
    expect(server.raw.settings_version).toBe(6)
    expect(optionNames(w)).toEqual(LIST)
    expect(selected(w)).toBe('feature/v0.2.0')
  })

  it('a GET answered after the save overwrites neither the saved value nor the kept list, and the controls do not stay waiting', async () => {
    const { w, context } = await show()
    const stale = structuredClone(server.raw)
    stale.merge_target_options = ['old-only']
    const staleRead = apiFake.hold()
    server.queueRead(() => staleRead.reply)
    const patch = apiFake.hold()
    let answerPatch = () => {}
    server.queueWrite((request) => {
      const body = request.body as { value: string }
      answerPatch = () => {
        server.raw.fields.merge_target_branch = checkField(body.value, true)
        server.raw.settings_version++
        server.targets(body.value)
        patch.release(apiFake.ok(structuredClone(server.raw)))
      }
      return patch.reply
    })
    await control(w).setValue('release/local')
    void context.value!.reload() // an event's read, started while the PATCH is unanswered
    await settle()
    answerPatch()
    await settle()
    staleRead.release(apiFake.ok(stale))
    await settle()
    expect(selected(w)).toBe('release/local')
    expect(optionNames(w)).toEqual(LIST)
    expect(optionNames(w)).not.toContain('old-only')
    expect(context.value!.targetCache.value?.options).toEqual(LIST)
    expect(context.value!.settings.value?.settingsVersion).toBe(7)
    expect(context.value!.status.value).toBe('ready')
    expect(control(w).attributes('disabled')).toBeUndefined()
  })

  it.each(['settings', 'runs/current'] as const)('keeps the safety lock when the %s read itself fails, even with a kept list', async (failed) => {
    const { w, context } = await show()
    server.lookupFails('timeout')
    server.failRead = failed
    await reread(context)
    expect(context.value!.status.value).toBe('error')
    expect(control(w).attributes('disabled')).toBeDefined()
    // A failed settings read keeps the last answer; a failed run read keeps the card locked.
    const button = w.find('[data-test="check-settings-refresh"]')
    expect(button.exists()).toBe(failed === 'runs/current')
    if (button.exists()) expect(button.attributes('disabled')).toBeDefined()
    await control(w).setValue('main')
    await settle()
    expect(server.writes()).toEqual([])
  })

  it.each([
    ['the card is locked', () => { server.raw.locked = true; server.raw.lock_reason = 'decision_in_progress' }],
    ['the gate locks its settings', () => { server.current.node_runs[0].gate.settings_locked = true }],
  ] as const)('keeps the safety lock when %s, even with a kept list', async (_name, lock) => {
    const { w, context } = await show()
    server.lookupFails('timeout')
    lock()
    await reread(context)
    expect(control(w).attributes('disabled')).toBeDefined()
    expect(refresh(w).attributes('disabled')).toBeDefined()
    await control(w).setValue('main')
    await settle()
    expect(server.writes()).toEqual([])
  })

  it.each([
    { run: 'idle', idleReason: 'waiting_confirm', node: 'open' },
    { run: 'running', idleReason: null, node: 'open' },
    { run: 'running', idleReason: null, node: 'pending' },
  ])('before the confirmation (run $run / $idleReason, card $node) another real candidate is saved with a new version, stays after GET, and confirm carries that version', async (s) => {
    server.current.status = s.run
    server.current.idle_reason = s.idleReason
    server.current.node_runs[0].status = s.node
    const { w, context } = await show()
    await control(w).setValue('main')
    await settle()
    expectLastWrite(server, { field: 'merge_target_branch', value: 'main', expected_settings_version: 6 })
    expect(server.raw.settings_version).toBe(7)
    await reread(context)
    expect(selected(w)).toBe('main')
    expect(await context.value!.decide('confirm')).toBe(true)
    const decision = server.decisions().at(-1)
    expect(decision?.path).toContain(`/nodes/${server.target.nodeId}/gate-decision`)
    expect(decision?.body).toMatchObject({ decision: 'confirm', expected_settings_version: 7 })
  })
})
