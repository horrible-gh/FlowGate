// What the unselected Designer shows and the menu and Explorer helpers its specs share: every area of the initial state, the open menus, a single click on an Explorer row, and the check that no row is selected.
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import { nextTick } from 'vue'
import { byTest, isShown } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { settle } from '@testkit/time/settle'

/** Whether the control carries the `disabled` attribute. */
export const isDisabled = (element: { attributes: (name: string) => string | undefined }): boolean => element.attributes('disabled') !== undefined

/** Command ids of the enabled and the disabled command items of one open menu. */
export function commandStates(pop: DOMWrapper<Element>) {
  const items = pop.findAll('[data-test="designer-menu-item"][data-command]')
  return {
    enabled: items.filter((item) => !isDisabled(item)).map((item) => item.attributes('data-command')),
    disabled: items.filter((item) => isDisabled(item)).map((item) => item.attributes('data-command')),
  }
}

/** The labels of the Explorer rows now on the screen. */
export const treeLabels = (wrapper: VueWrapper): string[] =>
  wrapper.findAll('[data-test="project-explorer-tree"] [data-test="project-explorer-label"]').map((label) => label.text())

/** The Explorer row (the element that carries `aria-selected`) with this label. */
export function treeRow(wrapper: VueWrapper, label: string) {
  const found = wrapper
    .findAll('[data-test="project-explorer-tree"] [data-explorer-row]')
    .find((row) => row.find('[data-test="project-explorer-label"]').text() === label)
  if (!found) throw new Error(`row not rendered: ${label}`)
  return found
}

/** One plain click on an Explorer row. */
export async function clickExplorerRow(wrapper: VueWrapper, label: string): Promise<void> {
  treeRow(wrapper, label).find('.explorer-row').element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
  await nextTick()
  await settle(6)
}

/** Every area of the initial-state design, as the user sees it right after entry. */
export function expectUnselectedState(wrapper: VueWrapper): void {
  // Center: an empty frame — no Flow tabs, no guide text, no Canvas.
  const workspace = byTest(wrapper, 'designer-workspace')
  expect([...workspace.element.children].map((child) => child.getAttribute('data-test'))).toEqual(['designer-center-unselected'])
  expect(byTest(wrapper, 'designer-center-unselected').text()).toBe('')
  expect(wrapper.find('[data-test="designer-center"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="designer-flow-tab"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="designer-canvas"]').exists()).toBe(false)

  // Inspector: the bottom frame only — no line, no tabs, no Content.
  const inspector = byTest(wrapper, 'designer-inspector')
  expect(inspector.attributes('data-unselected')).toBe('true')
  expect(inspector.find('[data-test="designer-inspector-frame"]').exists()).toBe(true)
  expect(inspector.find('[data-test="designer-inspector-empty"]').exists()).toBe(false)
  expect(inspector.find('[data-test="designer-inspector-tabs"]').exists()).toBe(false)
  expect(inspector.find('[data-test="designer-inspector-body"]').exists()).toBe(false)
  expect(inspector.text()).toBe('')

  // Minimap: on screen, dimmed and unavailable.
  const minimap = byTest(wrapper, 'designer-bottom-minimap')
  expect(minimap.classes()).toContain('is-unavailable')
  expect(minimap.attributes('aria-disabled')).toBe('true')

  // Right Tool Panel: the tab row stays, every tab unavailable, no part shown.
  const right = byTest(wrapper, 'designer-right-dock')
  expect(right.attributes('data-unselected')).toBe('true')
  const tools = right.findAll('[data-test="designer-right-tool-tabs"] [role="tab"]')
  expect(tools.map((tab) => tab.text())).toEqual(['대화', '팔레트', 'Git'])
  expect(tools.every(isDisabled)).toBe(true)
  for (const pane of right.findAll('[data-test^="designer-right-pane-"]')) expect(isShown(pane.element)).toBe(false)

  // Left navigation: the title row is dimmed and its collapse button unavailable, the Project tree stays shown.
  const left = byTest(wrapper, 'designer-left-dock')
  expect(left.attributes('data-unselected')).toBe('true')
  expect(byTest(wrapper, 'designer-explorer-header').classes()).toContain('is-unavailable')
  expect(isDisabled(byTest(wrapper, 'designer-left-collapse'))).toBe(true)
  expect(isDisabled(byTest(wrapper, 'project-explorer-search'))).toBe(false)
  expect(isDisabled(byTest(wrapper, 'project-explorer-refresh'))).toBe(true)

  // Toolbar: every tool on screen and unavailable (undo, redo, select, arrange, 2 run, 4 view, 4 density, archive, attachments, files, test cases).
  const toolbar = byTest(wrapper, 'designer-toolbar')
  expect(toolbar.attributes('aria-disabled')).toBe('true')
  expect(toolbar.classes()).toContain('is-unavailable')
  const buttons = toolbar.findAll('button')
  expect(buttons.length).toBe(18)
  expect(buttons.every(isDisabled)).toBe(true)
}

/** No row is selected; the F148 active Project band is distinct from selection and there is no active Flow. */
export function expectNoSelectionUi(wrapper: VueWrapper): void {
  const root = byTest(wrapper, 'project-explorer-tree')
  expect(root.findAll('[aria-selected="true"]')).toHaveLength(0)
  expect(root.findAll('[aria-current]').map(row => row.attributes('data-row-id'))).toEqual(['project:p'])
  expect(root.findAll('.explorer-row.is-selected')).toHaveLength(0)
  expect(root.findAll('.explorer-row.is-active')).toHaveLength(1)
  expect(treeRow(wrapper, 'Alpha').find('.explorer-row').classes()).toContain('is-active')
  expect(root.find('.ui-badge').exists()).toBe(false)
  expect(root.text()).not.toContain('현재')
}
