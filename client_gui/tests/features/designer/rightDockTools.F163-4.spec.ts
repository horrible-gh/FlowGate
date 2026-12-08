/**
 * F163-4: the right tools' screen state (rightDockTools.ts) and the right Dock's tab ×, drag (order / out to a window)
 * and floating windows. The Conversation, Git and File parts are prop-recording stand-ins; the settings save is stubbed.
 */
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'

vi.mock('@shared/api', async (original) => ({
  ...await original<typeof import('@shared/api')>(),
  patchRequest: vi.fn(async () => ({ data: { settings: {} } })),
}))

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import DesignerRightDock from '@/features/designer/shell/DesignerRightDock.vue'
import type { DesignerRightDockTool } from '@/features/designer/shell/designerLayout'
import {
  closeTool, dockedTools, floatingFromField, floatingToField, floatingTools, focusFloatingTool, moveTool, openFile, orderFromField,
  orderToField, resetRightDockTools, resetRightDockToolsForTest, rightDockTools, setFloating, shownDockTab, shownDockTool,
} from '@/features/designer/shell/rightDockTools'
import { hiddenTabs, resetDesignerViewSettingsForTest } from '@/features/settings/preferences/designerViewSettings'

registerAppMessages(i18n)

const ConversationStub = defineComponent({
  name: 'ConversationPanel',
  props: { groupId: { type: String, default: null }, active: { type: Boolean, default: false } },
  setup: (props) => () => h('section', { 'data-test': 'conversation-panel', 'data-active': String(props.active) }, [
    h('div', { 'data-test': 'conversation-log' }),
    h('textarea', { 'data-test': 'conversation-input' }),
  ]),
})
const GitStub = defineComponent({ name: 'DesignerGitPanel', setup: () => () => h('section', { 'data-test': 'designer-git-panel' }) })
const FileStub = defineComponent({
  name: 'DesignerFileExplorer',
  props: { flow: { type: Object, default: null } },
  setup: (props) => () => h('section', { 'data-test': 'file-explorer', 'data-group': (props.flow as { groupId?: string } | null)?.groupId ?? '' }),
})

let wrapper: VueWrapper<any> | null = null

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  resetRightDockToolsForTest()
  resetDesignerViewSettingsForTest()
})

/** Spies a test put on the DOM's prototypes (scrollModel), taken off after it. */
const cleanups: (() => void)[] = []

afterEach(() => {
  while (cleanups.length > 0) cleanups.pop()!()
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
})

const FLOW = { groupId: 'flowgate.v02test.0163', name: 'Right tools' }

/**
 * The Dock as the Shell feeds it: the tabs from `dockedTools`, the tab shown from `shownDockTool`. `extra` may be a
 * `reactive` object a test changes later (e.g. the last Flow closing).
 */
async function mountDock(chosen: DesignerRightDockTool = 'conversation', extra: Record<string, unknown> = {}) {
  const Host = defineComponent({
    setup: () => () => h(DesignerRightDock, {
      projectId: 'flowgate', activeFlow: FLOW, collapsed: false, ...extra,
      tools: dockedTools(), tool: shownDockTool(chosen),
      'onUpdate:tool': (tool: DesignerRightDockTool) => { chosen = tool },
    }),
  })
  wrapper = mount(Host, {
    attachTo: document.body,
    global: { plugins: [i18n], stubs: { ConversationPanel: ConversationStub, DesignerGitPanel: GitStub, DesignerFileExplorer: FileStub } },
  })
  await flushPromises()
  return wrapper
}

const tabKeys = () => [...document.querySelectorAll<HTMLElement>('[data-test="designer-right-tool-tabs"] [role="tab"]')].map((b) => b.dataset.tab)
const windowOf = (tool: string) => document.querySelector(`[data-test="designer-right-window"][data-tool="${tool}"]`)

function rect(el: Element, left: number, top: number, width: number, height: number) {
  el.getBoundingClientRect = () => ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
}

function pointer(type: string, target: EventTarget, x: number, y: number) {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 })
  Object.defineProperty(event, 'pointerId', { value: 1 })
  target.dispatchEvent(event)
}

/** Whether the element has a layout box as a browser gives it: in the page and under no `display: none` (v-show). */
function laidOut(el: Element): boolean {
  if (!el.isConnected) return false
  for (let e: Element | null = el; e; e = e.parentElement) if ((e as HTMLElement).style?.display === 'none') return false
  return true
}

/**
 * A scroll box as a browser keeps it (jsdom has no layout): it reads and takes 0 while it has no layout box (CSSOM View),
 * and its position is lost whenever the box is moved in the page (a Teleport). `getClientRects` follows the same rule.
 */
function scrollModel(el: HTMLElement) {
  let top = 0
  Object.defineProperty(el, 'scrollTop', { configurable: true, get: () => (laidOut(el) ? top : 0), set: (v: number) => { if (laidOut(el)) top = v } })
  Object.defineProperty(el, 'scrollLeft', { configurable: true, get: () => 0, set: () => {} })
  const rects = vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (this: Element) {
    return (laidOut(this) ? [{}] : []) as unknown as DOMRectList
  })
  const insertBefore = Node.prototype.insertBefore
  const moves = vi.spyOn(Node.prototype, 'insertBefore').mockImplementation(function (this: Node, node: Node, child: Node | null) {
    const result = insertBefore.call(this, node, child)
    if (node.contains(el)) top = 0
    return result
  } as typeof insertBefore)
  cleanups.push(() => rects.mockRestore(), () => moves.mockRestore())
  return { get kept() { return top }, scroll: (v: number) => { top = v; el.dispatchEvent(new Event('scroll')) } }
}

/** Lays the tab row out (each tab 60px wide from x=1000, y 0–40) and drags `tool`'s tab to (x, y). */
async function dragTab(tool: string, x: number, y: number) {
  const header = document.querySelector('[data-test="designer-right-header"]')!
  rect(header, 1000, 0, 300, 40)
  const buttons = [...header.querySelectorAll('[role="tab"]')]
  buttons.forEach((b, i) => rect(b, 1000 + i * 60, 4, 60, 32))
  const button = buttons.find((b) => (b as HTMLElement).dataset.tab === tool)!
  pointer('pointerdown', button.querySelector('.designer-right-tab-label')!, 1010, 20)
  pointer('pointermove', document, x - 5, y)
  pointer('pointermove', document, x, y)
  pointer('pointerup', document, x, y)
  await flushPromises()
}

describe('rightDockTools — state and stored forms (F163-1 §4)', () => {
  it('starts with the default order, only File floating and closed', () => {
    expect(rightDockTools.order).toEqual(['conversation', 'palette', 'git', 'file'])
    expect(rightDockTools.floating).toEqual(['file'])
    expect(rightDockTools.fileOpen).toBe(false)
    expect(dockedTools()).toEqual(['conversation', 'palette', 'git'])
    expect(floatingTools()).toEqual([])
  })

  it('moves, floats, closes and opens', () => {
    moveTool('git', 0)
    expect(rightDockTools.order).toEqual(['git', 'conversation', 'palette', 'file'])
    setFloating('palette', true)
    expect(rightDockTools.floating).toEqual(['palette', 'file'])
    expect(dockedTools()).toEqual(['git', 'conversation'])
    closeTool('conversation')
    expect(hiddenTabs.conversation).toBe(true)
    expect(dockedTools()).toEqual(['git'])
    expect(shownDockTool('conversation')).toBe('git')
    openFile()
    expect(floatingTools()).toEqual(['palette', 'file'])
    expect(rightDockTools.focus.key).toBe('file')
    closeTool('file')
    expect(rightDockTools.fileOpen).toBe(false)
    expect(hiddenTabs.file).toBe(false)
    resetRightDockTools()
    expect(rightDockTools.order).toEqual(['conversation', 'palette', 'git', 'file'])
    expect(rightDockTools.floating).toEqual(['file'])
  })

  it('tells the Window menu the tab really shown and brings a tool out in a window forward', () => {
    expect(shownDockTab('conversation')).toBe('conversation')
    setFloating('conversation', true)
    expect(shownDockTab('conversation')).toBe('palette')
    const seq = rightDockTools.focus.seq
    expect(focusFloatingTool('conversation')).toBe(true)
    expect(rightDockTools.focus).toEqual({ key: 'conversation', seq: seq + 1 })
    expect(focusFloatingTool('git')).toBe(false)
    closeTool('conversation')
    expect(focusFloatingTool('conversation')).toBe(false)
    expect(rightDockTools.focus.seq).toBe(seq + 1)
    for (const tool of ['palette', 'git'] as const) setFloating(tool, true)
    expect(shownDockTab('conversation')).toBeNull()
  })

  it('reads and writes the two fields, defaults for anything strange', () => {
    expect(orderToField(['file', 'git', 'palette', 'conversation'])).toBe('file,git,palette,conversation')
    expect(orderFromField('file,git,palette,conversation')).toEqual(['file', 'git', 'palette', 'conversation'])
    for (const bad of ['git,git,palette,file', 'conversation,palette,git', 'a,b,c,d', '', null, 3]) {
      expect(orderFromField(bad)).toEqual(['conversation', 'palette', 'git', 'file'])
    }
    expect(floatingToField(['file', 'conversation'])).toBe('conversation,file')
    expect(floatingToField([])).toBe('')
    expect(floatingFromField('')).toEqual([])
    expect(floatingFromField('file,git')).toEqual(['git', 'file'])
    for (const bad of ['git,git', 'chat', ',', undefined]) expect(floatingFromField(bad)).toEqual(['file'])
  })
})

describe('DesignerRightDock — × / drag / windows (F163-4)', () => {
  it('closes a tab with its × without selecting it, and the 탭 보이기 switch reads off', async () => {
    await mountDock('conversation')
    const close = document.querySelector('[data-test="designer-right-tab-close"][data-tool="git"]') as HTMLElement
    expect(close.textContent).toBe('')
    expect(close.getAttribute('title')).toBe('Git 닫기')
    // The pointer's way only: not part of the tab's name; the keyboard's way is Delete on the tab.
    expect(close.getAttribute('aria-hidden')).toBe('true')
    expect(close.getAttribute('role')).toBeNull()
    close.click()
    await flushPromises()
    expect(hiddenTabs.git).toBe(true)
    expect(tabKeys()).toEqual(['conversation', 'palette'])
    expect(wrapper!.findComponent(DesignerRightDock).emitted('update:tool')).toBeUndefined()
  })

  it('closes the focused tab with Delete and moves the focus to the tab shown next', async () => {
    await mountDock('conversation')
    const tablist = document.querySelector('[data-test="designer-right-tool-tabs"]')!
    expect(tablist.getAttribute('aria-keyshortcuts')).toBe('Delete')
    const hint = document.getElementById(tablist.getAttribute('aria-describedby')!)!
    expect(hint.textContent).toBe('탭에서 Delete 키를 누르면 그 도구를 닫습니다')
    const tab = tablist.querySelector('[data-tab="conversation"]') as HTMLElement
    tab.focus()
    tab.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(hiddenTabs.conversation).not.toBe(true)
    tab.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(hiddenTabs.conversation).toBe(true)
    expect(tabKeys()).toEqual(['palette', 'git'])
    expect((document.activeElement as HTMLElement).dataset.tab).toBe('palette')
  })

  it('does not close a tab with Delete while there is no work target', async () => {
    await mountDock('conversation', { unselected: true, activeFlow: null })
    const tab = document.querySelector('[data-test="designer-right-tool-tabs"] [data-tab="git"]') as HTMLElement
    tab.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true, cancelable: true }))
    await flushPromises()
    expect(hiddenTabs.git).not.toBe(true)
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
  })

  it('puts a tab dropped just off the row (5px below it) into a window, not back in the row', async () => {
    await mountDock('conversation')
    await dragTab('git', 1100, 45)
    expect(rightDockTools.order).toEqual(['conversation', 'palette', 'git', 'file'])
    expect(rightDockTools.floating).toEqual(['git', 'file'])
    expect(windowOf('git')).not.toBeNull()
  })

  it('moves nothing when a drop leaves the tabs as they are on screen (a lone tab dropped on its own place)', async () => {
    // Palette and Git out in windows, File closed: the Conversation is the only tab.
    setFloating('palette', true)
    setFloating('git', true)
    await mountDock('conversation')
    expect(tabKeys()).toEqual(['conversation'])
    await dragTab('conversation', 1050, 20)
    expect(rightDockTools.order).toEqual(['conversation', 'palette', 'git', 'file'])
    // Palette and Git come back in front of nothing they were not in front of before.
    setFloating('palette', false)
    setFloating('git', false)
    await flushPromises()
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
  })

  it('keeps the places of the tools out in a window when a drop leaves the tabs as they are', async () => {
    moveTool('git', 1)
    setFloating('git', true)
    await mountDock('conversation')
    expect(tabKeys()).toEqual(['conversation', 'palette'])
    // Palette dropped after the last tab — where it already is.
    await dragTab('palette', 1290, 20)
    expect(rightDockTools.order).toEqual(['conversation', 'git', 'palette', 'file'])
    // A drop that does change the row still moves the tool in the full order.
    await dragTab('palette', 1010, 20)
    expect(rightDockTools.order).toEqual(['palette', 'conversation', 'git', 'file'])
  })

  it('reorders a tab dropped inside the row', async () => {
    await mountDock()
    await dragTab('conversation', 1290, 20)
    expect(rightDockTools.order).toEqual(['palette', 'git', 'conversation', 'file'])
    expect(tabKeys()).toEqual(['palette', 'git', 'conversation'])
  })

  it('puts a tab dropped outside the row into a window and back with 「오른쪽 탭으로」, keeping the same part', async () => {
    await mountDock('conversation')
    const panel = document.querySelector('[data-test="conversation-panel"]')!
    const input = panel.querySelector('textarea')!
    input.value = '쓰던 글'
    await dragTab('conversation', 600, 300)
    expect(rightDockTools.floating).toEqual(['conversation', 'file'])
    expect(tabKeys()).toEqual(['palette', 'git'])
    const win = windowOf('conversation')!
    expect(win.querySelector('[data-test="conversation-panel"]')).toBe(panel)
    expect(panel.getAttribute('data-active')).toBe('true')
    expect(document.querySelector('.ui-modeless-title')!.textContent).toContain('대화')

    ;(document.querySelector('[data-test="designer-right-window-dock"][data-tool="conversation"]') as HTMLElement).click()
    await flushPromises()
    expect(windowOf('conversation')).toBeNull()
    expect(rightDockTools.floating).toEqual(['file'])
    expect(tabKeys()).toEqual(['conversation', 'palette', 'git'])
    const back = document.querySelector('[data-test="designer-right-pane-conversation"] [data-test="conversation-panel"]')
    expect(back).toBe(panel)
    expect((back!.querySelector('textarea') as HTMLTextAreaElement).value).toBe('쓰던 글')
  })

  it('keeps the Conversation log scrolled where it was when it goes out to a window and back', async () => {
    await mountDock('conversation')
    const log = document.querySelector('[data-test="conversation-log"]') as HTMLElement
    const box = scrollModel(log)
    box.scroll(240)
    expect(log.scrollTop).toBe(240)

    // Out: the pane is hidden before the window's element is there, then the box is moved into the window.
    await dragTab('conversation', 600, 300)
    expect(windowOf('conversation')!.contains(log)).toBe(true)
    expect(log.scrollTop).toBe(240)

    // Scrolled in the window, then back to its tab.
    box.scroll(90)
    ;(document.querySelector('[data-test="designer-right-window-dock"][data-tool="conversation"]') as HTMLElement).click()
    await flushPromises()
    expect(document.querySelector('[data-test="designer-right-pane-conversation"]')!.contains(log)).toBe(true)
    expect(log.scrollTop).toBe(90)
  })

  it('shows the File tool\'s "open a Flow" line with no work target, as a tab and as a window', async () => {
    rightDockTools.floating = []
    rightDockTools.fileOpen = true
    await mountDock('file', { unselected: true, activeFlow: null })
    const pane = document.querySelector('[data-test="designer-right-pane-file"]') as HTMLElement
    expect(pane.style.display).not.toBe('none')
    expect(pane.querySelector('[data-test="designer-right-file-no-flow"]')!.textContent).toBe('Flow를 열면 그 Flow의 파일이 보입니다')
    expect(pane.querySelector('[data-test="file-explorer"]')).toBeNull()
    // The other parts still are not made with no work target.
    expect(document.querySelector('[data-test="designer-right-pane-conversation"]')).toBeNull()
    wrapper!.unmount()
    wrapper = null
    document.body.innerHTML = ''

    resetRightDockToolsForTest()
    await mountDock('conversation', { unselected: true, activeFlow: null })
    openFile()
    await flushPromises()
    const win = windowOf('file')!
    expect(win.querySelector('[data-test="designer-right-file-no-flow"]')).not.toBeNull()
    expect(win.querySelector('[data-test="file-explorer"]')).toBeNull()
  })

  it('shows the File tab\'s "open a Flow" line when the last Flow closes while another tab was chosen', async () => {
    rightDockTools.floating = []
    rightDockTools.fileOpen = true
    const target = reactive<Record<string, unknown>>({ unselected: false, activeFlow: FLOW })
    await mountDock('conversation', target)
    const tabOf = (tool: string) => document.querySelector(`[data-test="designer-right-tool-tabs"] [data-tab="${tool}"]`) as HTMLButtonElement
    const shown = (test: string) => (document.querySelector(`[data-test="${test}"]`) as HTMLElement | null)?.style.display !== 'none'
    expect(tabOf('conversation').getAttribute('aria-selected')).toBe('true')

    // The last Flow closes: no work target.
    target.unselected = true
    target.activeFlow = null
    await flushPromises()
    expect(tabOf('file').getAttribute('aria-selected')).toBe('true')
    expect(tabOf('file').disabled).toBe(false)
    expect(tabOf('conversation').disabled).toBe(true)
    expect(shown('designer-right-pane-file')).toBe(true)
    expect(shown('designer-right-pane-conversation')).toBe(false)
    expect(document.querySelector('[data-test="designer-right-pane-file"] [data-test="designer-right-file-no-flow"]')!.textContent)
      .toBe('Flow를 열면 그 Flow의 파일이 보입니다')
    // The choice is kept: nothing asked the Shell to change it.
    expect(wrapper!.findComponent(DesignerRightDock).emitted('update:tool')).toBeUndefined()

    // A Flow opens again: the chosen tab comes back.
    target.unselected = false
    target.activeFlow = FLOW
    await flushPromises()
    expect(tabOf('conversation').getAttribute('aria-selected')).toBe('true')
    expect(shown('designer-right-pane-file')).toBe(false)
    expect(shown('designer-right-pane-conversation')).toBe(true)
  })

  it('every tool can go out to a window', async () => {
    rightDockTools.floating = []
    rightDockTools.fileOpen = true
    await mountDock('palette')
    for (const tool of ['palette', 'conversation', 'git', 'file']) {
      await dragTab(tool, 400, 400)
      expect(windowOf(tool), tool).not.toBeNull()
    }
    expect(tabKeys()).toEqual([])
  })

  it('opens File in a window first, titled with the project and Flow, closed by ✕', async () => {
    await mountDock()
    expect(windowOf('file')).toBeNull()
    openFile()
    await flushPromises()
    const win = windowOf('file')!
    expect(win.querySelector('[data-test="file-explorer"]')!.getAttribute('data-group')).toBe(FLOW.groupId)
    expect(document.querySelector('.ui-modeless-title')!.textContent).toBe('flowgate › F163(Right tools)')
    ;(document.querySelector('[data-modeless-action="close"]') as HTMLElement).click()
    await flushPromises()
    expect(rightDockTools.fileOpen).toBe(false)
    expect(windowOf('file')).toBeNull()
  })

  it('shows File as a tab with its line and 「창으로」', async () => {
    rightDockTools.floating = []
    rightDockTools.fileOpen = true
    await mountDock('file')
    const head = document.querySelector('[data-test="designer-right-file-head"]')!
    expect(head.querySelector('[data-test="designer-right-file-title"]')!.textContent).toBe('flowgate › F163(Right tools)')
    ;(head.querySelector('[data-test="designer-right-file-to-window"]') as HTMLElement).click()
    await flushPromises()
    expect(rightDockTools.floating).toEqual(['file'])
    expect(windowOf('file')!.querySelector('[data-test="file-explorer"]')).not.toBeNull()
  })
})
