import { beforeEach, describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import DesignerRightDock from '@/features/designer/shell/DesignerRightDock.vue'
import { openFile, resetRightDockToolsForTest, rightDockTools } from '@/features/designer/shell/rightDockTools'
import {
  DOCK_FLOW,
  dragTab,
  mountRightDock,
  prepareRightDock,
  scrollModel,
  tabKeys,
  windowOf,
} from '@testkit/seed/features/designer/shell/rightDockScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  prepareRightDock()
})

const FILE_TITLE = 'flowgate › F42(Right tools)'
const NO_FLOW_LINE = 'Flow를 열면 그 Flow의 파일이 보입니다'

const select = <T extends Element = HTMLElement>(selector: string): T => document.querySelector<T>(selector)!
const backToTab = async (tool: string) => {
  select(`[data-test="designer-right-window-dock"][data-tool="${tool}"]`).click()
  await settle()
}
/** Open the File tool as a tab (it starts out in a window). */
function fileAsTab(): void {
  rightDockTools.floating = []
  rightDockTools.fileOpen = true
}

describe('right Dock windows', () => {
  it('puts a tab dropped outside the row into a window and back with the "to tab" button, keeping the same part', async () => {
    await mountRightDock('conversation')
    const panel = select('[data-test="conversation-panel"]')
    const input = panel.querySelector('textarea')!
    input.value = '쓰던 글'

    await dragTab('conversation', 600, 300)
    expect(rightDockTools.floating).toEqual(['conversation', 'file'])
    expect(tabKeys()).toEqual(['palette', 'git'])
    expect(windowOf('conversation')!.querySelector('[data-test="conversation-panel"]')).toBe(panel)
    expect(panel.getAttribute('data-active')).toBe('true')
    expect(select('.ui-modeless-title').textContent).toContain('대화')

    await backToTab('conversation')
    expect(windowOf('conversation')).toBeNull()
    expect(rightDockTools.floating).toEqual(['file'])
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
    const back = select('[data-test="designer-right-pane-conversation"] [data-test="conversation-panel"]')
    expect(back).toBe(panel)
    expect(back.querySelector('textarea')!.value).toBe('쓰던 글')
  })

  it.fails('product bug: the Conversation log loses its scroll position when returning from a window to the tab', async () => {
    await mountRightDock('conversation')
    const log = select('[data-test="conversation-log"]')
    const box = scrollModel(log)
    box.scroll(240)
    expect(log.scrollTop).toBe(240)

    // Out: the pane is hidden before the window's element is there, then the box is moved into the window.
    await dragTab('conversation', 600, 300)
    expect(windowOf('conversation')!.contains(log)).toBe(true)
    expect(log.scrollTop).toBe(240)

    // Scrolled in the window, then back to its tab.
    box.scroll(90)
    await backToTab('conversation')
    expect(select('[data-test="designer-right-pane-conversation"]').contains(log)).toBe(true)
    expect(log.scrollTop).toBe(90)
  })

  it('shows the File tool\'s "open a Flow" line with no work target, as a tab and as a window', async () => {
    fileAsTab()
    const { wrapper } = await mountRightDock('file', { unselected: true, activeFlow: null })
    const pane = select('[data-test="designer-right-pane-file"]')
    expect(pane.style.display).not.toBe('none')
    expect(pane.querySelector('[data-test="designer-right-file-no-flow"]')!.textContent).toBe(NO_FLOW_LINE)
    expect(pane.querySelector('[data-test="file-explorer"]')).toBeNull()
    // The other parts are still not made with no work target.
    expect(document.querySelector('[data-test="designer-right-pane-conversation"]')).toBeNull()
    wrapper.unmount()

    resetRightDockToolsForTest()
    await mountRightDock('conversation', { unselected: true, activeFlow: null })
    openFile()
    await settle()
    const fileWindow = windowOf('file')!
    expect(fileWindow.querySelector('[data-test="designer-right-file-no-flow"]')).not.toBeNull()
    expect(fileWindow.querySelector('[data-test="file-explorer"]')).toBeNull()
  })

  it('shows the File tab\'s "open a Flow" line when the last Flow closes while another tab was chosen', async () => {
    fileAsTab()
    const target = reactive<Record<string, unknown>>({ unselected: false, activeFlow: DOCK_FLOW })
    const { wrapper } = await mountRightDock('conversation', target)
    const tabOf = (tool: string) => select<HTMLButtonElement>(`[data-test="designer-right-tool-tabs"] [data-tab="${tool}"]`)
    const shown = (test: string) => select(`[data-test="${test}"]`).style.display !== 'none'
    expect(tabOf('conversation').getAttribute('aria-selected')).toBe('true')

    // The last Flow closes: no work target.
    target.unselected = true
    target.activeFlow = null
    await settle()
    expect(tabOf('file').getAttribute('aria-selected')).toBe('true')
    expect(tabOf('file').disabled).toBe(false)
    expect(tabOf('conversation').disabled).toBe(true)
    expect(shown('designer-right-pane-file')).toBe(true)
    expect(shown('designer-right-pane-conversation')).toBe(false)
    expect(select('[data-test="designer-right-pane-file"] [data-test="designer-right-file-no-flow"]').textContent).toBe(NO_FLOW_LINE)
    // The choice is kept: nothing asked the Shell to change it.
    expect(wrapper.findComponent(DesignerRightDock).emitted('update:tool')).toBeUndefined()

    // A Flow opens again: the chosen tab comes back.
    target.unselected = false
    target.activeFlow = DOCK_FLOW
    await settle()
    expect(tabOf('conversation').getAttribute('aria-selected')).toBe('true')
    expect(shown('designer-right-pane-file')).toBe(false)
    expect(shown('designer-right-pane-conversation')).toBe(true)
  })

  it('lets every tool go out to a window', async () => {
    fileAsTab()
    await mountRightDock('palette')

    for (const tool of ['palette', 'conversation', 'git', 'file']) {
      await dragTab(tool, 400, 400)
      expect(windowOf(tool), tool).not.toBeNull()
    }
    expect(tabKeys()).toEqual([])
  })

  it('opens File in a window first, titled with the project and Flow, and closes it with its close button', async () => {
    await mountRightDock()
    expect(windowOf('file')).toBeNull()

    openFile()
    await settle()
    expect(windowOf('file')!.querySelector('[data-test="file-explorer"]')!.getAttribute('data-group')).toBe(DOCK_FLOW.groupId)
    expect(select('.ui-modeless-title').textContent).toBe(FILE_TITLE)

    select('[data-modeless-action="close"]').click()
    await settle()
    expect(rightDockTools.fileOpen).toBe(false)
    expect(windowOf('file')).toBeNull()
  })

  it('shows File as a tab with its title line and a button that puts it in a window', async () => {
    fileAsTab()
    await mountRightDock('file')
    const head = select('[data-test="designer-right-file-head"]')
    expect(head.querySelector('[data-test="designer-right-file-title"]')!.textContent).toBe(FILE_TITLE)

    head.querySelector<HTMLElement>('[data-test="designer-right-file-to-window"]')!.click()
    await settle()
    expect(rightDockTools.floating).toEqual(['file'])
    expect(windowOf('file')!.querySelector('[data-test="file-explorer"]')).not.toBeNull()
  })
})
