// settings window: a modeless window with Chat / Voice / AI tabs on top, the last place, size and tab
// remembered, always inside the viewport, and the AI tab's saves. The height follows the content unless resized by
// hand, and the Chat tab saves each change at once.
import { beforeEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { serveAiPrefs, mountSettings } from '@testkit/seed/features/conversation/settingsWindowFixture'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { SETTINGS_WINDOW_KEY, clampRect, parseStoredWindow } from '@/features/conversation/floatingWindow'
import { resetAiFavoritesCache } from '@shared/aiFavorites'

beforeEach(() => {
  serveAiPrefs()
  resetAiFavoritesCache()
})

describe('settings window', () => {
  it('opens as a modeless window with chat / voice / AI tabs on top; a press elsewhere keeps it open', async () => {
    const w = await mountSettings()
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    const win = w.get('[data-test="conv-settings"]')
    expect(win.attributes('aria-modal')).toBe('false')
    const tablist = w.get('[role="tablist"]')
    expect(tablist.attributes('aria-orientation')).toBe('horizontal')
    expect(w.findAll('[role="tab"]').map((b) => b.attributes('data-tab'))).toEqual(['chat', 'voice', 'ai'])
    expect(w.find('[data-test="conv-setting-context"]').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle()
    expect(w.find('[data-test="conv-settings"]').exists()).toBe(true)
    await w.get('[data-test="conv-settings-close"]').trigger('click')
    expect(w.find('[data-test="conv-settings"]').exists()).toBe(false)
  })

  it('switches the tab placement with one prop', async () => {
    const w = await mountSettings({ tabOrientation: 'vertical' })
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    expect(w.get('[role="tablist"]').attributes('aria-orientation')).toBe('vertical')
    expect(w.get('[data-test="conv-settings"]').classes()).toContain('is-vertical')
  })

  it('remembers the last tab, place and size and restores them on reopen, pulled inside the screen', async () => {
    localStorage.setItem(SETTINGS_WINDOW_KEY, JSON.stringify({ rect: { x: 5000, y: -40, width: 320, height: 300 }, tab: null }))
    const w = await mountSettings()
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    const style = (w.get('[data-test="conv-settings"]').element as HTMLElement).style
    expect(parseInt(style.left, 10) + parseInt(style.width, 10)).toBeLessThanOrEqual(window.innerWidth)
    expect(parseInt(style.top, 10)).toBeGreaterThanOrEqual(0)
    expect(style.width).toBe('320px')
    await w.findAll('[role="tab"]')[2].trigger('click')
    expect(parseStoredWindow(localStorage.getItem(SETTINGS_WINDOW_KEY)).tab).toBe('ai')
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    expect(w.get('[role="tab"][aria-selected="true"]').attributes('data-tab')).toBe('ai')
  })

  it('clampRect keeps every edge on screen and never grows past the viewport', () => {
    expect(clampRect({ x: -50, y: 900, width: 2000, height: 300 }, { width: 800, height: 600 }, { width: 280, height: 220 })).toEqual({ x: 4, y: 296, width: 792, height: 300 })
    expect(parseStoredWindow('{broken')).toEqual({ rect: null, tab: null, sized: false })
  })

  it('follows the content height; an old stored height (400) is not used, only a size set by hand', async () => {
    localStorage.setItem(SETTINGS_WINDOW_KEY, JSON.stringify({ rect: { x: 20, y: 20, width: 360, height: 400 }, tab: 'chat' }))
    expect(parseStoredWindow(localStorage.getItem(SETTINGS_WINDOW_KEY)).sized).toBe(false)
    const w = await mountSettings()
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    const el = () => w.get('[data-test="conv-settings"]').element as HTMLElement
    expect(el().style.height).toBe('')
    expect(parseInt(el().style.maxHeight, 10)).toBeLessThanOrEqual(window.innerHeight)

    // dragging the corner grip fixes the size, and it is remembered as set by hand
    await w.get('[data-test="conv-settings-resize"]').trigger('pointerdown', { button: 0, clientX: 100, clientY: 100 })
    document.dispatchEvent(Object.assign(new Event('pointermove'), { clientX: 120, clientY: 340 }))
    document.dispatchEvent(new Event('pointerup'))
    await settle()
    expect(el().style.height).not.toBe('')
    expect(parseStoredWindow(localStorage.getItem(SETTINGS_WINDOW_KEY)).sized).toBe(true)

    // a double-click on the grip goes back to the content height
    await w.get('[data-test="conv-settings-resize"]').trigger('dblclick')
    expect(el().style.height).toBe('')
    expect(parseStoredWindow(localStorage.getItem(SETTINGS_WINDOW_KEY)).sized).toBe(false)
  })

  it('the chat tab has no cancel or save and saves a change at once; a failure puts the old value back', async () => {
    // Start with a preset so switching to custom retains the same confirmed number.
    const w = await mountSettings({ settings: { ...DEFAULT_CHAT_SETTINGS, contextMode: 'recent', contextTurns: 5 } })
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    expect(w.find('[data-test="conv-settings-save"]').exists()).toBe(false)
    expect(w.text()).not.toContain('취소')
    await w.get('[data-test="conv-setting-send-action"]').setValue('copy_mention')
    const [patch, done] = w.emitted('save')![0] as [Record<string, unknown>, (ok: boolean) => void]
    expect(patch).toMatchObject({ send_action: 'copy_mention' })
    done(false)
    await settle()
    expect((w.get('[data-test="conv-setting-send-action"]').element as HTMLSelectElement).value).toBe(DEFAULT_CHAT_SETTINGS.sendAction)
    expect(w.find('[data-test="conv-settings"]').exists()).toBe(true)
    // an invalid typed number is not sent
    await w.get('[data-test="conv-setting-context"]').setValue('custom')
    await w.get('[data-test="conv-setting-turns"]').setValue('0')
    await w.get('[data-test="conv-setting-turns"]').trigger('change')
    expect(w.get('[data-test="conv-setting-turns"]').attributes('aria-invalid')).toBe('true')
    expect(w.emitted('save')).toHaveLength(1)
  })

  it('F139: command approval sits right above command time limit, stays usable in an unsaved chat and saves command_policy at once', async () => {
    const w = await mountSettings({ timeoutEnabled: false })
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    const rows = w.findAll('[data-test="conv-chat-settings"] > .csx-row').map((r) => r.attributes('data-test'))
    expect(rows.indexOf('conv-setting-command-policy-row')).toBe(rows.indexOf('conv-setting-command-limit-row') - 1)
    const select = w.get('[data-test="conv-setting-command-policy"]')
    expect((select.element as HTMLSelectElement).disabled).toBe(false)
    expect((select.element as HTMLSelectElement).value).toBe('user_approval')
    expect(select.findAll('option').map((o) => o.attributes('value'))).toEqual(['user_approval', 'always_approve', 'reject'])
    await select.setValue('always_approve')
    const [patch, done] = w.emitted('save')![0] as [Record<string, unknown>, (ok: boolean) => void]
    expect(patch).toMatchObject({ command_policy: 'always_approve' })
    done(false)
    await settle()
    expect((w.get('[data-test="conv-setting-command-policy"]').element as HTMLSelectElement).value).toBe('user_approval')
  })

  it('AI tab: pinned AI / chat max time / title AI / test self-check approval and the pin; no this-chat AI or max repeat', async () => {
    const w = await mountSettings()
    await w.get('[data-test="conv-settings-btn"]').trigger('click')
    await w.findAll('[role="tab"]')[2].trigger('click')
    await settle(3)
    const ai = w.get('[data-test="conv-ai-settings"]')
    expect(ai.findAll('.cas-label, .csx-label').map((l) => l.text())).toEqual(['고정한 AI', '채팅 최대 시간', '제목 짓기 AI', '테스트 검수모드 자동승인'])
    expect(w.find('[data-test="conv-setting-ai"]').exists()).toBe(false)
    expect(w.find('[data-test="conv-setting-repeat-decrease"]').exists()).toBe(false)
    const text = w.get('[data-test="conv-settings"]').text()
    for (const gone of ['이 대화의 AI', '최대 반복', '타임아웃', '시스템']) expect(text).not.toContain(gone)
    await w.get('[data-test="conv-setting-pin-add"]').setValue('p1')
    expect(w.findAll('[data-test="conv-setting-pins"] li').map((li) => li.attributes('data-provider-id'))).toEqual(['p1'])
    await w.get('[data-test="conv-setting-pin-remove"]').trigger('click')
    expect(w.find('[data-test="conv-setting-pins"]').exists()).toBe(false)
  })
})
