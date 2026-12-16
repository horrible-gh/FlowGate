import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { MERGE_TARGET_CACHE_MS } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { settingsNodeWrite } from '@/features/document'
import {
  LIST,
  mountQueueCard,
  queueServer,
  type QueueCard,
  type QueueServer,
  type WriteBody,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkSettingsQueueServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: QueueServer
let card: QueueCard
const ctx = () => card.context!
const TARGET = '[data-test="check-settings-target"]'
const toggle = (w: VueWrapper, name: string) => w.get(`[data-test="check-settings-${name}"]`)
const on = (w: VueWrapper, name: string) => toggle(w, name).attributes('aria-checked') === 'true'
const optionNames = (w: VueWrapper) => w.findAll(`${TARGET} option`).map(option => option.text())
const bodies = () => server.writes().map(request => request.body as WriteBody)
const unchecked = (branch: string) => ({ branch, checked: false, error: null, unmerge_supported: false, warnings: [] })

async function show(): Promise<VueWrapper> {
  const mounted = await mountQueueCard(server)
  card = mounted.card
  return mounted.wrapper
}

const view = () => {
  const s = ctx().settings.value!
  return { options: s.mergeTargetOptions, base: s.defaultTargetBranch, state: s.mergeTargetState, cached: ctx().cachedTargets() }
}

beforeEach(() => {
  server = queueServer()
})

describe('the merge contract and the opt-in', () => {
  it('an unrelated PATCH opts in, and options, inherited target, lookup status and options source stay as before', async () => {
    const w = await show()
    const before = view()
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(server.writes()[0]!.url).toContain('?keep_merge_targets=true')
    expect(ctx().settings.value?.fields.auto_approve.value).toBe(true)
    expect(ctx().settings.value?.mergeTargetsKept).toBeUndefined()
    expect(view()).toEqual(before)
    expect(optionNames(w)).toEqual(LIST)
    expect((w.get(TARGET).element as HTMLSelectElement).value).toBe('feature/v0.2.0')
    expect(w.get(TARGET).attributes('disabled')).toBeUndefined()
    // push, keep branch and Git scope take the same road
    await toggle(w, 'push').trigger('click')
    await settle(2)
    await toggle(w, 'keep-branch').trigger('click')
    await settle(2)
    await w.get('[data-test="check-settings-scope"] [data-value="commit"]').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve', 'push', 'keep_branch', 'merge_mode'])
    expect(server.writes().every(request => request.url.includes('keep_merge_targets=true'))).toBe(true)
    expect(view().options).toEqual(LIST)
    expect(server.reads()).toHaveLength(1)
  })

  it('a timed out lookup keeps the kept list in use after an unrelated PATCH', async () => {
    const w = await show()
    server.raw.merge_target_options = []
    server.raw.merge_target_state = {
      status: 'timeout',
      code: 'merge_target_options_timeout',
      reason: null,
      current: unchecked('feature/v0.2.0'),
      default: unchecked('feature/v0.2.0'),
    }
    await ctx().reload()
    await settle(2)
    expect(optionNames(w)).toEqual(LIST)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(ctx().settings.value?.mergeTargetState?.status).toBe('timeout')
    expect(ctx().cachedTargets()).toEqual(LIST)
    expect(optionNames(w)).toEqual(LIST)
    expect(w.get('[data-test="check-settings-target-state"]').text()).toBe('대상 조회 시간 초과')
    expect(w.get(TARGET).attributes('disabled')).toBeUndefined()
  })

  it('an answer without the marker from an older server is used as it is, with no merge and no extra read', async () => {
    server.honours = false
    const w = await show()
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(LIST)
    expect(ctx().settings.value?.mergeTargetsKept).toBeUndefined()
    expect(server.reads()).toHaveLength(1)
    expect(optionNames(w)).toEqual(LIST)
  })

  it('a marked answer is never taken as a full one: the views come from the earlier read only through the contract', async () => {
    await show()
    const prev = ctx().settings.value!
    const marked = await settingsNodeWrite(server.target.flowId, server.target.nodeId, 'auto_approve', true, prev.settingsVersion, undefined, { keepMergeTargets: true })
    await settle()
    expect(marked.mergeTargetsKept).toBe(true)
    expect(marked.mergeTargetOptions).toBeUndefined()
    expect(marked.mergeTargetState).toBeUndefined()
    expect(marked.defaultTargetBranch).toBeUndefined()
    expect(server.writes().at(-1)!.url).toContain('?keep_merge_targets=true')
    // without the option the call is the plain URL of before
    server.raw.settings_version = prev.settingsVersion!
    await settingsNodeWrite(server.target.flowId, server.target.nodeId, 'auto_approve', false, prev.settingsVersion)
    await settle()
    expect(server.writes().at(-1)!.url).not.toContain('keep_merge_targets')
  })

  it('an answer of another context is not merged: the full view is read', async () => {
    const w = await show()
    const release = server.holdNextWrite()
    const saving = ctx().change('auto_approve', true)
    await settle(2)
    server.raw.context = { run_id: 'run0148', graph_revision_no: 3, draft_version: 10 } // a run or Time Machine moved the card meanwhile
    server.raw.merge_target_options = ['feature/v0.2.0', 'main']
    release()
    expect(await saving).toBe(true)
    await settle(2)
    expect(ctx().settings.value?.context?.draft_version).toBe(10)
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['feature/v0.2.0', 'main'])
    expect(optionNames(w)).toEqual(['feature/v0.2.0', 'main'])
    expect(server.reads()).toHaveLength(2)
  })

  it('a PATCH answered after the Inspector left the card is not merged and keeps no candidates', async () => {
    await show()
    expect(ctx().targetCache.value?.options).toEqual(LIST)
    const release = server.holdNextWrite()
    await settle()
    expect(server.writes()).toEqual([])
    const saving = ctx().change('auto_approve', true)
    await settle(2)
    expect(server.writes()[0]!.url).toContain('?keep_merge_targets=true') // sent while the card was shown
    ctx().leave()
    expect(ctx().targetCache.value).toBeNull()
    release()
    expect(await saving).toBe(true)
    await settle(2)
    expect(ctx().settings.value?.fields.auto_approve.value).toBe(true)
    expect(ctx().targetCache.value).toBeNull()
    // the candidates were read in full instead of being left empty, and that read keeps nothing either
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(LIST)
    expect(ctx().cachedTargets()).toBeNull()
  })

  it('views older than the cache lifetime are not carried over: the PATCH does not opt in and the answer is full', async () => {
    const clock = fakeClock(5_000_000)
    const w = await show()
    clock.setNow(5_000_000 + MERGE_TARGET_CACHE_MS - 1)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(server.writes()[0]!.url).toContain('?keep_merge_targets=true')
    clock.setNow(5_000_000 + MERGE_TARGET_CACHE_MS + 1_000)
    await toggle(w, 'keep-branch').trigger('click')
    await settle(2)
    expect(server.writes()[1]!.url).not.toContain('keep_merge_targets')
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(LIST)
    expect(optionNames(w)).toEqual(LIST)
  })

  it('views that expire while the opt-in PATCH is on its way are read in full afterwards', async () => {
    const clock = fakeClock(7_000_000)
    await show()
    const release = server.holdNextWrite()
    const saving = ctx().change('auto_approve', true)
    await settle(2)
    clock.setNow(7_000_000 + MERGE_TARGET_CACHE_MS)
    release()
    await saving
    await settle(2)
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(LIST)
    expect(server.reads()).toHaveLength(2)
  })

  it('a merge_target_branch PATCH never opts in and replaces the views by its answer', async () => {
    const w = await show()
    server.raw.merge_target_options = ['main', 'release/local']
    await w.get(TARGET).setValue('release/local')
    await settle(2)
    expect(server.writes()[0]!.url).not.toContain('keep_merge_targets')
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect((w.get(TARGET).element as HTMLSelectElement).value).toBe('release/local')
  })

  it('views read before the card was left cannot back an opt-in after the return, not even for a PATCH sent at once', async () => {
    const w = await show()
    ctx().leave() // the Inspector went away; the candidates change meanwhile
    server.raw.merge_target_options = ['main', 'release/local']
    const finish = server.slowReads()
    const reading = ctx().reload() // back on the card: the full read is slow
    await settle(2)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(server.writes()[0]!.url).not.toContain('keep_merge_targets') // the old views are not a ground to keep
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    finish()
    await reading
    await settle(2)
    // a valid full answer is in: the opt-in is back
    await toggle(w, 'keep-branch').trigger('click')
    await settle(2)
    expect(server.writes()[1]!.url).toContain('?keep_merge_targets=true')
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
  })

  it('the first read still shows the card as not read, and the refresh button alone waits for a candidate re-read', async () => {
    const finish = server.slowReads()
    const w = await show()
    expect(ctx().status.value).toBe('loading')
    expect(w.get('[data-test="check-settings-auto-approve-value"]').attributes('disabled')).toBeDefined()
    finish()
    await settle(2)
    expect(w.get('[data-test="check-settings-auto-approve-value"]').attributes('disabled')).toBeUndefined()
    server.raw.merge_target_options = []
    server.raw.merge_target_state = {
      status: 'failed',
      code: 'merge_target_options_unavailable',
      reason: 'probe_failed',
      current: unchecked('feature/v0.2.0'),
      default: unchecked('feature/v0.2.0'),
    }
    await ctx().reload()
    await settle(2)
    const finishRefresh = server.slowReads()
    await w.get('[data-test="check-settings-refresh"]').trigger('click')
    await settle(2)
    expect(w.get('[data-test="check-settings-refresh"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="check-settings-auto-approve-value"]').attributes('disabled')).toBeUndefined() // never a lock
    expect(w.get('[data-test="check-settings-push"]').attributes('disabled')).toBeUndefined()
    finishRefresh()
    await settle(2)
  })

  it('the public context API keeps its members: decide, reload, acquire, release, leave, change', async () => {
    await show()
    const c = ctx()
    for (const name of ['decide', 'reload', 'acquire', 'release', 'leave', 'change', 'replay', 'hasRequest', 'cachedTargets', 'dropTargets'] as const) {
      expect(typeof c[name]).toBe('function')
    }
    expect(c.reload.length).toBe(0) // (refreshMergeTargets = false, keeps = rights())
    expect(c.decide.length).toBe(2) // (decision, comment?)
    expect(await c.reload()).toBe(true)
    expect(await c.change('not_a_setting', 1)).toBe(false)
  })
})
