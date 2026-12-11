import { beforeEach, describe, expect, it } from 'vitest'
import { MERGE_TARGET_CACHE_MS } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  CHECK_TARGET_LIST,
  checkField,
  checkTargetServer,
  control,
  expectNothingKept,
  mountCheck,
  optionNames,
  refresh,
  reread,
  selected,
  switchableCheck,
  type CheckTargetServer,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkTargetServer'

let server: CheckTargetServer
beforeEach(() => {
  server = checkTargetServer()
})
const show = () => mountCheck(() => server.target)
const LIST = CHECK_TARGET_LIST

describe('kept confirmed merge targets before the confirmation', () => {
  it.each(['timeout', 'failed'] as const)('after a %s the selection stays, another kept name is saved by PATCH, and a refresh brings the live list back', async (status) => {
    const { w, context } = await show()
    expect(optionNames(w)).toEqual(LIST)
    server.failing = status
    server.lookupFails(status)
    await reread(context)
    // A lookup failure inside a successful read: no common error, the error line stays, the choice stays open.
    expect(context.value!.status.value).toBe('ready')
    expect(context.value!.settings.value?.mergeTargetState?.status).toBe(status)
    expect(w.get('[data-test="check-settings-target-state"]').text()).toBe(status === 'timeout' ? '대상 조회 시간 초과' : '대상 조회 실패')
    expect(optionNames(w)).toEqual(LIST)
    expect(selected(w)).toBe('feature/v0.2.0')
    expect(control(w).attributes('disabled')).toBeUndefined()
    expect(w.find('[data-test="check-settings-target-display"]').exists()).toBe(false)
    expect(refresh(w).attributes('disabled')).toBeUndefined()
    await control(w).setValue('release/local')
    await settle()
    expect(server.writes()).toHaveLength(1)
    expect(server.writes()[0].body).toEqual({ field: 'merge_target_branch', value: 'release/local', expected_settings_version: 6 })
    expect(server.raw.settings_version).toBe(7)
    expect(context.value!.settings.value?.settingsVersion).toBe(7)
    expect(selected(w)).toBe('release/local')
    // GET again while the lookup still fails: the saved name is still the chosen kept option.
    await reread(context)
    expect(selected(w)).toBe('release/local')
    expect(optionNames(w)).toEqual(LIST)
    server.failing = null
    server.lookupSucceeds(['main', 'release/local'])
    await refresh(w).trigger('click')
    await settle()
    expect(server.reads().map((request) => request.query)).toContainEqual({ refresh_merge_targets: 'true' })
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect(selected(w)).toBe('release/local')
    expect(w.find('[data-test="check-settings-target-state"]').exists()).toBe(false)
    // Without the kept list in memory, the stored choice comes back from the server alone.
    context.value!.dropTargets()
    await reread(context)
    expect(selected(w)).toBe('release/local')
    expect(server.raw.fields.merge_target_branch).toEqual(checkField('release/local', true))
  })

  it('each confirmed answer replaces the kept list; names beside a failed answer are never listed', async () => {
    const { w, context } = await show()
    server.lookupSucceeds(['main'])
    await reread(context)
    expect(optionNames(w)).toEqual(['main'])
    server.lookupFails('failed')
    await reread(context)
    expect(optionNames(w)).toEqual(['main'])
    // A failed answer carrying names (not the server contract) is still no live list.
    server.raw.merge_target_options = ['invented']
    await reread(context)
    expect(optionNames(w)).toEqual(['main'])
    expect(optionNames(w)).not.toContain('invented')
  })

  it('does not use the kept list once it is 5 minutes old: no invented list, the error and the refresh stay', async () => {
    const clock = fakeClock(1_000_000)
    const { w, context } = await show()
    server.lookupFails('timeout')
    clock.setNow(1_000_000 + MERGE_TARGET_CACHE_MS - 1)
    await reread(context)
    expect(optionNames(w)).toEqual(LIST)
    clock.setNow(1_000_000 + MERGE_TARGET_CACHE_MS)
    await reread(context)
    expectNothingKept(server, w, 'feature/v0.2.0')
    expect(server.writes()).toEqual([])
  })

  it('drops the kept list by its own timer after 5 minutes', async () => {
    const clock = fakeClock()
    const { context } = await show()
    await context.value!.reload()
    expect(context.value!.targetCache.value).toMatchObject({
      projectId: server.target.projectId,
      flowId: server.target.flowId,
      nodeKey: server.target.nodeId,
      workBase: 'feature/v0.2.0',
      options: LIST,
    })
    await clock.advance(MERGE_TARGET_CACHE_MS - 1)
    expect(context.value!.targetCache.value).not.toBeNull()
    await clock.advance(1)
    expect(context.value!.targetCache.value).toBeNull()
  })

  it('does not use the kept list for another work base, and does not bring it back for the old one', async () => {
    const { w, context } = await show()
    server.lookupFails('timeout', 'main')
    await reread(context)
    expectNothingKept(server, w, 'main')
    server.lookupFails('timeout', 'feature/v0.2.0')
    await reread(context)
    expectNothingKept(server, w, 'feature/v0.2.0')
  })

  it('does not use the kept list for another project', async () => {
    const { context } = await show()
    server.lookupFails('timeout')
    await reread(context)
    expect(context.value!.cachedTargets(server.target.projectId)).toEqual(LIST)
    expect(context.value!.cachedTargets(`${server.target.projectId}_other`)).toBeNull()
  })

  it.each(['nodeId', 'flowId'] as const)('drops the kept list when the Inspector moves to another %s and back', async (key) => {
    const { w, kept, away, back } = await switchableCheck(server, key)
    expect(kept.targetCache.value?.options).toEqual(LIST)
    away()
    await settle()
    expect(kept.targetCache.value).toBeNull()
    server.lookupFails('timeout')
    back()
    await settle()
    expectNothingKept(server, w, 'feature/v0.2.0')
  })
})
