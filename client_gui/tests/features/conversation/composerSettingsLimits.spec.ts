// settings command time limit and chat max time (v02test.0108 F108-6): number and unit rows save at once and show what the server kept.
import { beforeEach, describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { settle } from '@testkit/time/settle'
import { mountSettings, serveAiPrefs } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'

type Done = (ok: boolean) => void
const num = (w: VueWrapper, key: string) => w.get(`[data-test="conv-setting-${key}-value"]`).element as HTMLInputElement
const unit = (w: VueWrapper, key: string) => w.get(`[data-test="conv-setting-${key}-unit"]`).element as HTMLSelectElement
const saves = (w: VueWrapper) => (w.emitted('save') ?? []) as [Record<string, unknown>, Done][]
const lastPatch = (w: VueWrapper) => saves(w)[saves(w).length - 1][0]
const answerLast = (w: VueWrapper, ok: boolean) => saves(w).at(-1)![1](ok)
async function open(w: VueWrapper, tabIndex = 0) {
  await w.get('[data-test="conv-settings-btn"]').trigger('click')
  await w.findAll('[role="tab"]')[tabIndex].trigger('click')
  await settle(3)
}

beforeEach(() => {
  serveAiPrefs()
})

describe('settings command time limit and chat max time (v02test.0108 F108-6)', () => {
  it('chat tab: command time limit starts at 5 minutes with no-limit, hour, minute, second options; the old timeout row is gone', async () => {
    const w = await mountSettings()
    await open(w)
    expect(w.find('[data-test="conv-setting-timeout"]').exists()).toBe(false)
    expect(w.get('[data-test="conv-setting-command-limit-row"]').text()).toContain('명령 실행 제한')
    expect([...unit(w, 'command-limit').options].map((o) => o.text)).toEqual(['제한 없음', '시간', '분', '초'])
    expect(num(w, 'command-limit').value).toBe('5')
    expect(unit(w, 'command-limit').value).toBe('minute')
    expect(w.get('[data-test="conv-settings"]').text()).not.toContain('타임아웃')
  })

  it('AI tab: chat max time starts at no limit with the number box disabled', async () => {
    const w = await mountSettings()
    await open(w, 2)
    expect(unit(w, 'chat-limit').value).toBe('none')
    expect(num(w, 'chat-limit').disabled).toBe(true)
    expect(num(w, 'chat-limit').placeholder).toBe('—')
    expect(num(w, 'chat-limit').value).toBe('')
  })

  it('a unit pick saves the number times the new unit at once (1 from no limit); no limit saves 0 / null', async () => {
    const w = await mountSettings()
    await open(w)
    await w.get('[data-test="conv-setting-command-limit-unit"]').setValue('second')
    expect(lastPatch(w)).toMatchObject({ command_timeout_seconds: 5 })
    answerLast(w, true)
    await w.get('[data-test="conv-setting-command-limit-unit"]').setValue('none')
    expect(lastPatch(w)).toMatchObject({ command_timeout_seconds: 0 })
    expect(num(w, 'command-limit').disabled).toBe(true)
    answerLast(w, true)
    await w.findAll('[role="tab"]')[2].trigger('click')
    await settle(3)
    await w.get('[data-test="conv-setting-chat-limit-unit"]').setValue('hour')
    expect(lastPatch(w)).toMatchObject({ timeout_seconds: 3600 })
    expect(num(w, 'chat-limit').value).toBe('1')
  })

  it('a typed number saves on Enter, out-of-range values are pulled to the nearest end, Esc puts the value back', async () => {
    const w = await mountSettings()
    await open(w)
    const input = w.get('[data-test="conv-setting-command-limit-value"]')
    await input.setValue('90')
    await input.trigger('keydown', { key: 'Enter' })
    expect(lastPatch(w)).toMatchObject({ command_timeout_seconds: 1800 })
    expect(num(w, 'command-limit').value).toBe('30')
    expect(unit(w, 'command-limit').value).toBe('minute')
    answerLast(w, false)
    await settle()
    expect(num(w, 'command-limit').value).toBe('5')
    const count = saves(w).length
    await input.setValue('12a')
    expect(num(w, 'command-limit').value).toBe('12')
    await input.trigger('keydown', { key: 'Escape' })
    expect(num(w, 'command-limit').value).toBe('5')
    expect(w.find('[data-test="conv-settings"]').exists()).toBe(true)
    await input.setValue('0')
    await input.trigger('blur')
    expect(saves(w).length).toBe(count)
    expect(num(w, 'command-limit').value).toBe('5')
  })

  it('reopens a stored value in the largest unit that divides it, and keeps both rows disabled for an unsaved chat', async () => {
    const w = await mountSettings({ settings: { ...DEFAULT_CHAT_SETTINGS, commandTimeoutSeconds: 90, timeoutSeconds: 604800 } })
    await open(w)
    expect([num(w, 'command-limit').value, unit(w, 'command-limit').value]).toEqual(['90', 'second'])
    await w.findAll('[role="tab"]')[2].trigger('click')
    await settle(3)
    expect([num(w, 'chat-limit').value, unit(w, 'chat-limit').value]).toEqual(['168', 'hour'])
    const z = await mountSettings({ settings: { ...DEFAULT_CHAT_SETTINGS, commandTimeoutSeconds: 0 }, timeoutEnabled: false })
    await open(z)
    expect(unit(z, 'command-limit').value).toBe('none')
    expect(unit(z, 'command-limit').disabled).toBe(true)
    await z.findAll('[role="tab"]')[2].trigger('click')
    await settle(3)
    expect(unit(z, 'chat-limit').disabled).toBe(true)
  })

  // Review rej_01M8H1QY7FT8KQFR
  it('a unit pick pulled back to the shown unit puts the select back (30 minutes stays 30 minutes, no save)', async () => {
    const w = await mountSettings({ settings: { ...DEFAULT_CHAT_SETTINGS, commandTimeoutSeconds: 1800 } })
    await open(w)
    expect([num(w, 'command-limit').value, unit(w, 'command-limit').value]).toEqual(['30', 'minute'])
    await w.get('[data-test="conv-setting-command-limit-unit"]').setValue('hour')
    await settle()
    expect(w.emitted('save')).toBeUndefined()
    expect([num(w, 'command-limit').value, unit(w, 'command-limit').value]).toEqual(['30', 'minute'])
  })

  it('a typed number too big to be exact is still pulled to the upper end', async () => {
    const w = await mountSettings()
    await open(w)
    const input = w.get('[data-test="conv-setting-command-limit-value"]')
    await input.setValue('9007199254740992')
    await input.trigger('keydown', { key: 'Enter' })
    expect(lastPatch(w)).toMatchObject({ command_timeout_seconds: 1800 })
    expect([num(w, 'command-limit').value, unit(w, 'command-limit').value]).toEqual(['30', 'minute'])
    answerLast(w, true)
    await input.setValue('9'.repeat(400))
    await input.trigger('blur')
    expect(lastPatch(w)).toMatchObject({ command_timeout_seconds: 1800 })
    expect(num(w, 'command-limit').value).toBe('30')
  })

  it('an invalid typed context number does not hold back the command limit or the chat max time (only the times are sent)', async () => {
    const w = await mountSettings()
    await open(w)
    const answerAll = () => saves(w).forEach(([, done]) => done(true))
    await w.get('[data-test="conv-setting-context"]').setValue('custom')
    answerAll()
    await w.get('[data-test="conv-setting-turns"]').setValue('')
    await w.get('[data-test="conv-setting-turns"]').trigger('change')
    expect(w.find('[data-test="conv-setting-turns-error"]').exists()).toBe(true)
    const before = saves(w).length
    await w.get('[data-test="conv-setting-command-limit-unit"]').setValue('second')
    expect(saves(w).length).toBe(before + 1)
    expect(lastPatch(w)).toEqual({ command_timeout_seconds: 5 })
    answerAll()
    await w.findAll('[role="tab"]')[2].trigger('click')
    await settle(3)
    await w.get('[data-test="conv-setting-chat-limit-unit"]').setValue('hour')
    expect(saves(w).length).toBe(before + 2)
    expect(lastPatch(w)).toMatchObject({ timeout_seconds: 3600 })
    expect('send_action' in lastPatch(w)).toBe(false)
    expect('context_turns' in lastPatch(w)).toBe(false)
  })

  it('a failed save redraws the confirmed settings, including a time the server already stored', async () => {
    const settings = reactive({ ...DEFAULT_CHAT_SETTINGS })
    const w = await mountSettings({ settings })
    await open(w, 2)
    await w.get('[data-test="conv-setting-chat-limit-unit"]').setValue('hour')
    expect(lastPatch(w)).toMatchObject({ timeout_seconds: 3600 })
    // The session kept the chat's stored time (its own PATCH passed) while /me/chat-settings failed.
    settings.timeoutSeconds = 3600
    answerLast(w, false)
    await settle()
    expect([num(w, 'chat-limit').value, unit(w, 'chat-limit').value]).toEqual(['1', 'hour'])
  })
})
