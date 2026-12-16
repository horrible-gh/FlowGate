import { beforeEach, describe, expect, it } from 'vitest'
import DesignerRightDock from '@/features/designer/shell/DesignerRightDock.vue'
import { hiddenTabs } from '@/features/settings/preferences/designerViewSettings'
import { mountRightDock, prepareRightDock, tabKeys } from '@testkit/seed/features/designer/shell/rightDockScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  prepareRightDock()
})

const keydown = (target: Element, key: string) =>
  target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))

describe('right Dock tab close', () => {
  it('closes a tab with its × without selecting it, and the tab switch in Preferences reads off', async () => {
    const { wrapper } = await mountRightDock('conversation')
    const close = document.querySelector<HTMLElement>('[data-test="designer-right-tab-close"][data-tool="git"]')!

    expect(close.textContent).toBe('')
    expect(close.getAttribute('title')).toBe('Git 닫기')
    // The × is the pointer's way only: not part of the tab's name. The keyboard's way is Delete on the tab.
    expect(close.getAttribute('aria-hidden')).toBe('true')
    expect(close.getAttribute('role')).toBeNull()

    close.click()
    await settle()
    expect(hiddenTabs.git).toBe(true)
    expect(tabKeys()).toEqual(['conversation', 'palette'])
    expect(wrapper.findComponent(DesignerRightDock).emitted('update:tool')).toBeUndefined()
  })

  it('closes the focused tab with Delete and moves the focus to the tab shown next', async () => {
    await mountRightDock('conversation')
    const tablist = document.querySelector('[data-test="designer-right-tool-tabs"]')!
    expect(tablist.getAttribute('aria-keyshortcuts')).toBe('Delete')
    const hint = document.getElementById(tablist.getAttribute('aria-describedby')!)!
    expect(hint.textContent).toBe('탭에서 Delete 키를 누르면 그 도구를 닫습니다')

    const tab = tablist.querySelector<HTMLElement>('[data-tab="conversation"]')!
    tab.focus()
    keydown(tab, 'Enter')
    await settle()
    expect(hiddenTabs.conversation).not.toBe(true)

    keydown(tab, 'Delete')
    await settle()
    expect(hiddenTabs.conversation).toBe(true)
    expect(tabKeys()).toEqual(['palette', 'git'])
    expect((document.activeElement as HTMLElement).dataset.tab).toBe('palette')
  })

  it('does not close a tab with Delete while there is no work target', async () => {
    await mountRightDock('conversation', { unselected: true, activeFlow: null })
    const tab = document.querySelector<HTMLElement>('[data-test="designer-right-tool-tabs"] [data-tab="git"]')!

    keydown(tab, 'Delete')
    await settle()
    expect(hiddenTabs.git).not.toBe(true)
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
  })
})
