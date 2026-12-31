import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { closeSettingsWindows, meWindowsUi, preferencesWindowUi } from '@/core/overlay/settingsWindows'
import { modelessStyle, TASKBAR_STYLES, type TaskbarStyle } from '@/core/overlay/modelessRegistry'
import { setPanes } from '@/core/overlay/panes'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

const SCREENS = ['designer', 'project', 'git', 'ai', 'settings'].map((key) => ({ key, label: `tab ${key}`, icon: 'M4 5h16v14H4z' }))
const TABS = [{ ...SCREENS[0]!, current: true, closable: false }, { ...SCREENS[4]!, current: false, closable: true }]
const SCREEN_KEYS = ['designer', 'project', 'git', 'ai', 'settings']
const WINDOW_KEYS = ['theme', 'my-ai', 'agents', 'cards', 'preferences']

beforeEach(() => {
  onTestFinished(() => {
    closeSettingsWindows()
    setPanes(null)
    modelessStyle.value = 'flowgate'
  })
})

async function openMenu(style: TaskbarStyle, props: Record<string, unknown> = {}): Promise<VueWrapper> {
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: { designer_taskbar_style: style } }))
  const { wrapper } = await mountApp(DesignerTaskbar, { route: '/', props: { screens: SCREENS, tabs: TABS, hasFlow: true, ...props } })
  await settle(2)
  expect(modelessStyle.value).toBe(style)
  await wrapper.get('.menu-trigger').trigger('click')
  await settle(2)
  return wrapper
}

const keysIn = (wrapper: VueWrapper) => wrapper.findAll('[data-card]').map((item) => item.attributes('data-card'))
const item = (wrapper: VueWrapper, key: string) => wrapper.get(`[data-card="${key}"]`)
const focused = () => document.activeElement?.getAttribute('data-card')

describe('the taskbar menu', () => {
  it.each(TASKBAR_STYLES)('%s: lists the same ten items in two groups, then the help line', async (style) => {
    const wrapper = await openMenu(style)
    if (style === 'classic') {
      expect(wrapper.findAll('.classic-group b').map((line) => line.text())).toEqual(['화면', '창', '도움말'])
      for (const [group, keys] of [['screens', SCREEN_KEYS], ['windows', WINDOW_KEYS]] as const) {
        await wrapper.get(`.classic-group[data-group="${group}"]`).trigger('click')
        await settle(2)
        // The open sub-menu is drawn after the first-level lines, one of which is the help line.
        expect(keysIn(wrapper)).toEqual(['help', ...keys])
      }
      return
    }
    expect(wrapper.findAll('[role="menu"] [role="group"]').map((group) => group.attributes('aria-label'))).toEqual(['화면', '창'])
    expect(keysIn(wrapper)).toEqual([...SCREEN_KEYS, ...WINDOW_KEYS, 'help'])
    expect(wrapper.findAll('[data-card]').slice(4).map((row) => row.text())).toEqual(['tab settings', '테마', '내 AI', '에이전트', '내 카드 관리', '환경설정', '도움말'])
  })

  it.each(TASKBAR_STYLES)('%s: asks for the help site and closes the menu', async (style) => {
    const wrapper = await openMenu(style)
    await item(wrapper, 'help').trigger('click')
    expect(wrapper.emitted('help')).toHaveLength(1)
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
  })

  it('asks for the tab of a screen and marks the open tabs', async () => {
    const wrapper = await openMenu('flowgate')
    expect(SCREEN_KEYS.map((key) => item(wrapper, key).find('[data-test="menu-card-dot"]').exists())).toEqual([true, false, false, false, true])
    await item(wrapper, 'project').trigger('click')
    expect(wrapper.emitted('tab')).toEqual([['project']])
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
  })

  it('leaves a screen that cannot be opened unavailable, and marks one that is open as a window', async () => {
    const withGit = (more: Record<string, unknown>) => SCREENS.map((screen) => (screen.key === 'git' ? { ...screen, ...more } : screen))
    const wrapper = await openMenu('flowgate', { hasFlow: false, screens: withGit({ disabled: true }) })
    expect(item(wrapper, 'git').attributes('aria-disabled')).toBe('true')
    await item(wrapper, 'git').trigger('click')
    expect(wrapper.emitted('tab')).toBeUndefined()
    expect(wrapper.find('[role="menu"]').exists()).toBe(true)

    await wrapper.setProps({ screens: withGit({ open: true }) })
    expect(item(wrapper, 'git').attributes('aria-disabled')).toBeUndefined()
    expect(item(wrapper, 'git').attributes('data-card-state')).toBe('open')
    await item(wrapper, 'git').trigger('click')
    expect(wrapper.emitted('tab')).toEqual([['git']])
  })

  it('shows the Designer before it opens a window from another tab, and opens none when that is refused', async () => {
    setPanes('settings', ['designer', 'settings'])
    let answer = false
    let asked = 0
    const wrapper = await openMenu('flowgate', { toDesigner: async () => { asked += 1; return answer } })
    await item(wrapper, 'theme').trigger('click')
    await settle(2)
    expect([asked, meWindowsUi.theme.open]).toEqual([1, false])

    answer = true
    await wrapper.get('.menu-trigger').trigger('click')
    await item(wrapper, 'preferences').trigger('click')
    await settle(2)
    expect([asked, preferencesWindowUi.open]).toEqual([2, true])
  })

  it('opens My AI in one window and marks it on any of the window tabs', async () => {
    const wrapper = await openMenu('flowgate')
    await item(wrapper, 'my-ai').trigger('click')
    await settle(3)
    expect(document.querySelectorAll('[data-test="ai-manage-window"]')).toHaveLength(1)
    await wrapper.get('.menu-trigger').trigger('click')
    expect(item(wrapper, 'my-ai').attributes('data-card-state')).toBe('open')
  })

  it('moves through the items with the arrow keys, Home and End, and Esc closes', async () => {
    const wrapper = await openMenu('flowgate')
    const press = async (key: string) => { await wrapper.get('[role="menu"]').trigger('keydown', { key }) }
    expect(focused()).toBe('designer')
    await press('ArrowDown')
    expect(focused()).toBe('project')
    await press('End')
    expect(focused()).toBe('help')
    await press('ArrowDown')
    expect(focused()).toBe('designer')
    await press('ArrowUp')
    expect(focused()).toBe('help')
    await press('Home')
    expect(focused()).toBe('designer')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(1)
    expect(wrapper.find('[role="menu"]').exists()).toBe(false)
  })
})
