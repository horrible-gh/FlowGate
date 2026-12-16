import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { FIELD_SAVED_MS } from '@/features/designer/inspector/features/gateCard/useGateContext'
import {
  LIST,
  mountQueueCard,
  queueServer,
  refusal,
  type WriteBody,
} from '@testkit/seed/features/designer/inspector/features/checkSettings/checkSettingsQueueServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const TARGET = '[data-test="check-settings-target"]'
const toggle = (w: VueWrapper, name: string) => w.get(`[data-test="check-settings-${name}"]`)
const on = (w: VueWrapper, name: string) => toggle(w, name).attributes('aria-checked') === 'true'
const optionNames = (w: VueWrapper) => w.findAll(`${TARGET} option`).map(option => option.text())

describe('saving the settings one field at a time', () => {
  it('push on and the chosen branch are shown while the write is unanswered, as saving and never as saved', async () => {
    const server = queueServer()
    const { wrapper: w } = await mountQueueCard(server)
    const release = server.holdNextWrite()
    await toggle(w, 'push').trigger('click')
    await settle(2)
    expect(on(w, 'push')).toBe(true)
    expect(w.get('[data-field-state="saving"][data-mark-field="push"]').text()).toBe('저장 중…')
    expect(w.find('[data-field-state="saved"]').exists()).toBe(false)
    release()
    await settle(2)
    expect(on(w, 'push')).toBe(true)
    expect(w.get('[data-field-state="saved"][data-mark-field="push"]').text()).toBe('저장됨')
    const releaseTarget = server.holdNextWrite()
    await w.get(TARGET).setValue('release/local')
    await settle(2)
    expect((w.get(TARGET).element as HTMLSelectElement).value).toBe('release/local')
    expect(w.find('[data-test="check-settings-target-display"]').exists()).toBe(false)
    releaseTarget()
    await settle(2)
    expect((w.get(TARGET).element as HTMLSelectElement).value).toBe('release/local')
  })

  it('saved is shown only for the field whose answer carried the requested value, and goes away by itself', async () => {
    const clock = fakeClock()
    const { wrapper: w, card } = await mountQueueCard(queueServer())
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(card.context!.fieldStates.value).toEqual({ auto_approve: 'saved' })
    await clock.advance(FIELD_SAVED_MS)
    await settle(2)
    expect(card.context!.fieldStates.value).toEqual({})
    expect(w.find('[data-field-state]').exists()).toBe(false)
  })

  it('a refusal brings the confirmed push value back, marks the field failed and offers a retry', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    server.failNextWrite(refusal('gate_settings_invalid', 'origin_not_configured'))
    await toggle(w, 'push').trigger('click')
    await settle(2)
    expect(on(w, 'push')).toBe(false)
    expect(card.context!.fieldStates.value.push).toBe('failed')
    expect(w.get('[data-field="push"]').attributes('title')).toContain('원격 반영 사용 불가')
    await w.get('[data-test="check-settings-retry"][data-mark-field="push"]').trigger('click')
    await settle(2)
    expect(server.writes().map(request => request.body as WriteBody).map(b => [b.field, b.value])).toEqual([['push', true], ['push', true]])
    expect(on(w, 'push')).toBe(true)
    expect(card.context!.fieldStates.value.push).toBe('saved')
    expect(w.find('[data-test="check-settings-retry"]').exists()).toBe(false)
    expect(w.find('[data-field="push"]').exists()).toBe(false)
  })

  it('quick successive changes of different fields are all sent, in order, each with the version of the answer before', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    const release = server.holdNextWrite()
    await toggle(w, 'auto-approve-value').trigger('click')
    await toggle(w, 'push').trigger('click')
    await toggle(w, 'keep-branch').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve']) // one in flight; the others wait their turn
    expect(on(w, 'auto-approve-value')).toBe(true)
    expect(on(w, 'push')).toBe(true)
    expect(on(w, 'keep-branch')).toBe(true)
    expect(ctx().fieldStates.value).toEqual({ auto_approve: 'saving', push: 'saving', keep_branch: 'saving' })
    release()
    await settle(2)
    expect(bodies().map(b => [b.field, b.value, b.expected_settings_version])).toEqual([['auto_approve', true, 6], ['push', true, 7], ['keep_branch', true, 8]])
    expect(server.raw.settings_version).toBe(9)
    expect(ctx().settings.value?.settingsVersion).toBe(9)
    expect(Object.keys(ctx().pending.value)).toEqual([])
    expect(on(w, 'auto-approve-value') && on(w, 'push') && on(w, 'keep-branch')).toBe(true)
    expect(optionNames(w)).toEqual(LIST)
  })

  it('a value typed again for a field still waiting replaces the waiting one (latest wins); both inputs are answered by that save', async () => {
    const server = queueServer()
    const { card } = await mountQueueCard(server)
    const ctx = () => card.context!
    const release = server.holdNextWrite()
    const first = ctx().change('auto_approve', true)
    const second = ctx().change('push', true)
    const third = ctx().change('push', false)
    await settle(2)
    expect(ctx().pending.value).toEqual({ auto_approve: true, push: false })
    release()
    expect(await Promise.all([first, second, third])).toEqual([true, true, true])
    expect(server.writes().map(request => request.body as WriteBody).map(b => [b.field, b.value])).toEqual([['auto_approve', true], ['push', false]])
    expect(server.value('push')).toBe(false)
  })

  it('a value typed while the same field is in flight is sent after it, with the next version', async () => {
    const server = queueServer()
    const { card } = await mountQueueCard(server)
    const ctx = () => card.context!
    const release = server.holdNextWrite()
    const a = ctx().change('auto_approve', true)
    await settle(2)
    const b = ctx().change('auto_approve', false)
    release()
    expect(await Promise.all([a, b])).toEqual([true, true])
    await settle(2)
    expect(server.writes().map(request => request.body as WriteBody).map(x => [x.field, x.value, x.expected_settings_version])).toEqual([['auto_approve', true, 6], ['auto_approve', false, 7]])
    expect(server.value('auto_approve')).toBe(false)
    expect(ctx().settings.value?.fields.auto_approve.value).toBe(false)
  })

  it('a server refusal of one field leaves the others saved and the confirmed value of the refused one', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    server.failNextWrite(refusal('gate_settings_invalid', 'push_requires_origin'))
    const refused = ctx().change('push', true)
    const kept = ctx().change('keep_branch', true)
    expect(await Promise.all([refused, kept])).toEqual([false, true])
    await settle(2)
    expect(ctx().fieldStates.value.push).toBe('failed')
    expect(ctx().fieldStates.value.keep_branch).toBe('saved')
    expect(server.value('keep_branch')).toBe(true)
    expect(on(w, 'push')).toBe(false)
    expect(on(w, 'keep-branch')).toBe(true)
    // the refused one was read again before the next write, so the version was current
    expect(server.writes().map(request => (request.body as WriteBody).expected_settings_version)).toEqual([6, 6])
  })

  it('failures are kept per field: two refused fields both show their own icon', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    server.failNextWrite(refusal('node_settings_locked'))
    server.failNextWrite(refusal('gate_settings_invalid', 'origin_not_configured'))
    await Promise.all([ctx().change('auto_approve', true), ctx().change('push', true)])
    await settle(2)
    expect(w.find('[data-field="auto_approve"]').exists()).toBe(true)
    expect(w.find('[data-field="push"]').exists()).toBe(true)
    expect(w.findAll('[data-test="check-settings-retry"]')).toHaveLength(2)
    await ctx().change('auto_approve', true)
    await settle(2)
    expect(w.find('[data-field="auto_approve"]').exists()).toBe(false)
    expect(w.find('[data-field="push"]').exists()).toBe(true)
  })

  it('a background read does not lock the controls, and a toggle goes out at once while the slow Git read is unanswered', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    const finish = server.slowReads()
    const reading = card.context!.reload()
    await settle(2)
    expect(card.context!.status.value).toBe('ready') // stale-while-revalidate: never 'loading' again
    expect(w.get('[data-test="check-settings-auto-approve-value"]').attributes('disabled')).toBeUndefined()
    expect(w.get(TARGET).attributes('disabled')).toBeUndefined()
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve']) // sent while the read is unanswered
    expect(on(w, 'auto-approve-value')).toBe(true)
    finish()
    await reading
    await settle(2)
    expect(on(w, 'auto-approve-value')).toBe(true) // the late read did not bring the old value back
    expect(server.value('auto_approve')).toBe(true)
  })

  it('a read that lands only after the queue ended is read again, bringing the candidates and values of the server', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    const finish = server.slowReads()
    const reading = card.context!.reload()
    await settle(2)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve']) // the queue is done, the read is still unanswered
    expect(server.reads()).toHaveLength(2)
    server.raw.merge_target_options = ['main', 'release/local']
    finish()
    await reading
    await settle(2)
    expect(server.reads()).toHaveLength(3) // the dropped read was recovered by one more read
    expect(card.context!.settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect(on(w, 'auto-approve-value')).toBe(true)
  })

  it('a second field changed while the slow read is still unanswered is written at once; the recovery read comes after and shows the latest state', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    const finish = server.slowReads()
    const reading = ctx().reload()
    await settle(2)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve']) // first PATCH answered, the GET is still on its way
    expect(server.reads()).toHaveLength(2)
    const second = ctx().change('push', true)
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['auto_approve', 'push']) // not held back by the unanswered GET
    expect(bodies()[1]!.expected_settings_version).toBe(7)
    expect(await second).toBe(true)
    expect(server.reads()).toHaveLength(2) // the recovery waits for the slow read
    server.raw.merge_target_options = ['main', 'release/local']
    finish()
    await reading
    await settle(2)
    expect(server.reads()).toHaveLength(3) // one recovery read, after both writes
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    expect(ctx().settings.value?.settingsVersion).toBe(server.raw.settings_version)
    expect(on(w, 'auto-approve-value')).toBe(true)
    expect(server.value('push')).toBe(true)
    expect(ctx().settings.value?.fields.push?.value).toBe(true)
  })

  it('after an ordinary save has finished, a read dropped as stale is still recovered', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    await toggle(w, 'keep-branch').trigger('click') // an ordinary save first: its recover() ends at once
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['keep_branch'])
    expect(server.reads()).toHaveLength(1)
    const finish = server.slowReads()
    const reading = card.context!.reload()
    await settle(2)
    await toggle(w, 'auto-approve-value').trigger('click')
    await settle(2)
    expect(bodies().map(b => b.field)).toEqual(['keep_branch', 'auto_approve'])
    expect(server.reads()).toHaveLength(2)
    server.raw.merge_target_options = ['main', 'release/local']
    finish()
    await reading
    await settle(2)
    expect(server.reads()).toHaveLength(3) // the follow-up read is not lost
    expect(card.context!.settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    expect(optionNames(w)).toEqual(['main', 'release/local'])
    expect(on(w, 'auto-approve-value')).toBe(true)
  })

  it('after an ordinary save has finished, a refused version still brings the follow-up read of the server version', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    const bodies = () => server.writes().map(request => request.body as WriteBody)
    await toggle(w, 'keep-branch').trigger('click')
    await settle(2)
    expect(ctx().settings.value?.settingsVersion).toBe(7)
    expect(server.reads()).toHaveLength(1)
    server.raw.settings_version = 20 // another client wrote meanwhile
    server.raw.merge_target_options = ['main', 'release/local']
    server.failNextWrite(refusal('gate_context_changed'))
    expect(await ctx().change('auto_approve', true)).toBe(false)
    await settle(2)
    expect(server.reads()).toHaveLength(2) // the recovery read was sent
    expect(ctx().settings.value?.settingsVersion).toBe(20)
    expect(ctx().settings.value?.mergeTargetOptions).toEqual(['main', 'release/local'])
    // and the next change goes out with the server version
    expect(await ctx().change('push', true)).toBe(true)
    expect(bodies()[bodies().length - 1]!.expected_settings_version).toBe(20)
  })

  it('a server or safety lock still switches every control off', async () => {
    const server = queueServer()
    server.raw.locked = true
    const { wrapper: w, card } = await mountQueueCard(server)
    for (const name of ['auto-approve-value', 'push', 'keep-branch']) {
      expect(toggle(w, name).attributes('disabled')).toBeDefined()
    }
    expect(await card.context!.change('auto_approve', true)).toBe(false)
    await settle(2)
    expect(server.writes()).toEqual([])
  })

  it('leaving and coming back shows the last confirmed values from the server, whatever was queued or refused', async () => {
    const server = queueServer()
    const { wrapper: w, card } = await mountQueueCard(server)
    const ctx = () => card.context!
    server.failNextWrite(refusal('gate_settings_invalid', 'origin_not_configured'))
    await Promise.all([ctx().change('push', true), ctx().change('auto_approve', true), ctx().change('keep_branch', true)])
    await settle(2)
    ctx().leave()
    ctx().dropTargets()
    await ctx().reload()
    await settle(2)
    expect([server.value('push'), server.value('auto_approve'), server.value('keep_branch')]).toEqual([false, true, true])
    expect(on(w, 'push')).toBe(false)
    expect(on(w, 'auto-approve-value')).toBe(true)
    expect(on(w, 'keep-branch')).toBe(true)
  })
})
