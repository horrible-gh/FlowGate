// The right Dock mounted the way the shell feeds it, with the Conversation, Git and File parts replaced by stand-ins that show
// what they were given, and the pointer, layout and scroll helpers the Dock specs share.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, ref, type Component } from 'vue'
import { onTestFinished, vi } from 'vitest'
import DesignerRightDock from '@/features/designer/shell/DesignerRightDock.vue'
import type { DesignerRightDockTool } from '@/features/designer/shell/designerLayout'
import { dockedTools, resetRightDockToolsForTest, shownDockTool } from '@/features/designer/shell/rightDockTools'
import { resetDesignerViewSettingsForTest } from '@/core/display/designerViewSettings'
import { resetRightDockSettingsForTest } from '@/core/display/rightDockSettings'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

/** The Flow the Dock works on; its id gives the File tool's line its Flow label. */
export const DOCK_FLOW = { groupId: 'flowgate.main.0042', name: 'Right tools' }

/** The Conversation part: records the project and Flow it got, whether it is the part shown, and holds a log and an input. */
export const ConversationStub = defineComponent({
  name: 'ConversationPanel',
  props: {
    projectId: { type: String, default: null },
    groupId: { type: String, default: null },
    active: { type: Boolean, default: false },
    attachmentsPending: { type: Number, default: -1 },
  },
  setup: (props) => () => h('section', {
    'data-test': 'conversation-panel',
    'data-project': props.projectId ?? '',
    'data-group': props.groupId ?? '',
    'data-active': String(props.active),
    'data-pending': String(props.attachmentsPending),
  }, [
    h('div', { 'data-test': 'conversation-log' }),
    h('textarea', { 'data-test': 'conversation-input' }),
  ]),
})

/** The Git part: records the project and Flow it got and whether it is the part shown; a click says its Git station opened. */
export const GitStub = defineComponent({
  name: 'DesignerGitPanel',
  props: { projectId: { type: String, default: null }, flow: { type: Object, default: null }, active: { type: Boolean, default: true } },
  emits: ['station-open'],
  setup: (props, { emit }) => () => h('section', {
    'data-test': 'designer-git-panel',
    'data-project': props.projectId ?? '',
    'data-group': (props.flow as { groupId?: string } | null)?.groupId ?? '',
    'data-active': String(props.active),
    onClick: () => emit('station-open', true),
  }),
})

/** The File part: records the Flow it got. */
export const FileStub = defineComponent({
  name: 'DesignerFileExplorer',
  props: { flow: { type: Object, default: null } },
  setup: (props) => () => h('section', {
    'data-test': 'file-explorer',
    'data-group': (props.flow as { groupId?: string } | null)?.groupId ?? '',
  }),
})

/** The three parts as `stubs` of `mountApp`. */
export const rightDockStubs: Record<string, Component> = {
  ConversationPanel: ConversationStub,
  DesignerGitPanel: GitStub,
  DesignerFileExplorer: FileStub,
}

/**
 * Put the page-wide state of the right tools and the Preferences tab switches back to a fresh page, and answer the saves a
 * closed tab makes and the waiting-request count (none); any other read gets "not found". Call it first in `beforeEach`.
 */
export function prepareRightDock(): void {
  resetRightDockSettingsForTest()
  resetRightDockToolsForTest()
  resetDesignerViewSettingsForTest()
  apiFake.on('GET /api/v1/*', notFound())
  apiFake.on('GET /api/v1/attachment-requests/counts', apiFake.ok({ total: 0, by_node: {} }))
  apiFake.on('PATCH /api/v1/me/ui-settings', apiFake.ok({ ok: true, settings: {} }))
}

/**
 * Mount the Dock as the shell feeds it: the tabs from `dockedTools()`, the tab shown from `shownDockTool(chosen)`. `extra`
 * props may be a `reactive` object a test changes later (e.g. the last Flow closing). The returned `chosen()` is the tab the
 * Dock last asked for.
 */
export async function mountRightDock(chosen: DesignerRightDockTool = 'conversation', extra: Record<string, unknown> = {}): Promise<{ wrapper: VueWrapper; chosen: () => DesignerRightDockTool }> {
  const current = ref<DesignerRightDockTool>(chosen)
  const Host = defineComponent({
    setup: () => () => h(DesignerRightDock, {
      projectId: 'flowgate', activeFlow: DOCK_FLOW, collapsed: false, ...extra,
      tools: dockedTools(), tool: shownDockTool(current.value),
      'onUpdate:tool': (tool: DesignerRightDockTool) => { current.value = tool },
    }),
  })
  const { wrapper } = await mountApp(Host, { stubs: rightDockStubs })
  await settle(2)
  return { wrapper, chosen: () => current.value }
}

/** The `data-tab` keys of the tabs of the Dock, in order. */
export const tabKeys = (): (string | undefined)[] =>
  [...document.querySelectorAll<HTMLElement>('[data-test="designer-right-tool-tabs"] [role="tab"]')].map((button) => button.dataset.tab)

/** The element a tool's window gives its content, or null when the tool has no window. */
export const windowOf = (tool: string): Element | null =>
  document.querySelector(`[data-test="designer-right-window"][data-tool="${tool}"]`)

/** Give an element the box a laid-out screen would report. */
export function rect(element: Element, left: number, top: number, width: number, height: number): void {
  element.getBoundingClientRect = () => ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top, toJSON: () => ({}) }) as DOMRect
}

/** A primary-button pointer event at (x, y) on the target. */
export function pointer(type: string, target: EventTarget, x: number, y: number): void {
  const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 })
  Object.defineProperty(event, 'pointerId', { value: 1 })
  target.dispatchEvent(event)
}

/**
 * Lay the tab row out (each tab 60px wide from x=1000, y 0 to 40) and drag the tab of `tool` to (x, y): a press on its name,
 * two moves and a release.
 */
export async function dragTab(tool: string, x: number, y: number): Promise<void> {
  const header = document.querySelector('[data-test="designer-right-header"]')!
  rect(header, 1000, 0, 300, 40)
  const buttons = [...header.querySelectorAll('[role="tab"]')]
  buttons.forEach((button, index) => rect(button, 1000 + index * 60, 4, 60, 32))
  const button = buttons.find((candidate) => (candidate as HTMLElement).dataset.tab === tool)!
  pointer('pointerdown', button.querySelector('.designer-right-tab-label')!, 1010, 20)
  pointer('pointermove', document, x - 5, y)
  pointer('pointermove', document, x, y)
  pointer('pointerup', document, x, y)
  await settle(2)
}

/** Whether the element has a layout box as a browser gives it: in the page and under no `display: none` (v-show). */
function laidOut(element: Element): boolean {
  if (!element.isConnected) return false
  for (let node: Element | null = element; node; node = node.parentElement) if ((node as HTMLElement).style?.display === 'none') return false
  return true
}

/**
 * A scroll box as a browser keeps it (jsdom has no layout): it reads and takes 0 while it has no layout box, and its position is
 * lost whenever the box is moved in the page (a Teleport). `getClientRects` follows the same rule. Put back after the test.
 */
export function scrollModel(element: HTMLElement): { readonly kept: number; scroll: (value: number) => void } {
  let top = 0
  Object.defineProperty(element, 'scrollTop', {
    configurable: true,
    get: () => (laidOut(element) ? top : 0),
    set: (value: number) => { if (laidOut(element)) top = value },
  })
  Object.defineProperty(element, 'scrollLeft', { configurable: true, get: () => 0, set: () => {} })
  const rects = vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (this: Element) {
    return (laidOut(this) ? [{}] : []) as unknown as DOMRectList
  })
  const insertBefore = Node.prototype.insertBefore
  const moves = vi.spyOn(Node.prototype, 'insertBefore').mockImplementation(function (this: Node, node: Node, child: Node | null) {
    const result = insertBefore.call(this, node, child)
    if (node.contains(element)) top = 0
    return result
  } as typeof insertBefore)
  onTestFinished(() => {
    rects.mockRestore()
    moves.mockRestore()
  })
  return {
    get kept() { return top },
    scroll: (value: number) => {
      top = value
      element.dispatchEvent(new Event('scroll'))
    },
  }
}
