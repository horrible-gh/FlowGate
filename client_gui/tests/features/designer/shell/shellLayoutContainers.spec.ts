import { beforeEach, describe, expect, it } from 'vitest'
import { activateCanvas, byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell, rightTabNames, selectRightTab } from '@testkit/seed/features/designer/shell/shellScreenSetup'

const dataTests = (element: Element) => [...element.children].map((child) => child.getAttribute('data-test'))

beforeEach(() => {
  prepareShell()
})

describe('DesignerShell containers', () => {
  it('builds Shell > Top + Body, Body > Left + Center + Right, Center > Workspace + Bottom', async () => {
    const wrapper = await mountDesignerShell()
    const shell = byTest(wrapper, 'designer-shell').element
    const child = (element: Element, test: string) => element.querySelector(`:scope > [data-test="${test}"]`)

    // The taskbar sits under the Body; parts without a data-test (hosts of windows) draw no element of their own.
    expect(dataTests(shell).filter((name) => name !== null)).toEqual(['designer-top', 'designer-body', 'designer-taskbar'])
    const body = child(shell, 'designer-body')!
    // a resize handle on each Dock ↔ Center line.
    expect(dataTests(body)).toEqual([
      'designer-left-dock',
      'designer-left-resize',
      'designer-center-column',
      'designer-right-resize',
      'designer-right-dock',
    ])
    const center = child(body, 'designer-center-column')!
    // The last child is the area a Flow terminal fills over the Canvas and the bottom Dock.
    expect(dataTests(center)).toEqual([
      'designer-workspace',
      'designer-bottom-resize',
      'designer-bottom-dock',
      'designer-terminal-fill',
    ])
    // The Bottom Dock lives in the Center column only — never a direct child of the Body.
    expect(child(body, 'designer-bottom-dock')).toBeNull()
    expect(byTest(wrapper, 'designer-bottom-dock').element.parentElement).toBe(center)
  })

  it('fills each container with its real part and no placeholder once a Flow is open', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)

    // the Top holds the real Header / Menu Bar / Toolbar, no placeholder.
    const top = byTest(wrapper, 'designer-top')
    expect(top.find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
    expect(dataTests(top.element)).toEqual(['designer-header', 'designer-menubar', 'designer-toolbar'])
    // the Workspace holds the Designer Center, no placeholder.
    const workspace = byTest(wrapper, 'designer-workspace')
    expect(workspace.find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
    expect(dataTests(workspace.element)).toEqual(['designer-center'])
    expect(workspace.find('[data-test="designer-center-no-flow"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-workspace-flow"]').exists()).toBe(false)
    // the Bottom Dock holds the real Inspector next to the real Minimap of the open Flow.
    const bottom = byTest(wrapper, 'designer-bottom-dock')
    expect(bottom.find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
    // The Minimap draws what the Canvas draws.
    const canvasNodes = wrapper.findAll('[data-test="designer-canvas-node"]').length
    expect(byTest(wrapper, 'designer-bottom-minimap').findAll('[data-test="designer-minimap-node"]')).toHaveLength(canvasNodes)
    // no Node selected leaves an empty Inspector area, no guidance text.
    expect(bottom.get('[data-test="designer-inspector-empty"]').text()).toBe('')
    expect(bottom.find('[data-test="designer-inspector"]').exists()).toBe(true)
    // The right Dock is the Tool Panel: the Conversation, Palette and Git tabs, the Conversation first, no placeholder.
    const right = byTest(wrapper, 'designer-right-dock')
    expect(right.find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
    expect(rightTabNames(wrapper)).toEqual(['대화', '팔레트', 'Git'])
    expect(right.find('[data-test="designer-right-pane-conversation"]').exists()).toBe(true)
    // The Palette part is made the first time its tab is shown.
    expect(right.find('[data-test="designer-palette"]').exists()).toBe(false)
    await selectRightTab(wrapper, '팔레트')
    expect(right.find('[data-test="designer-palette"]').exists()).toBe(true)
    // The left Dock holds the real Explorer, not a placeholder.
    expect(byTest(wrapper, 'designer-left-dock').find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
  })

  it('applies the initial layout sizes', async () => {
    const wrapper = await mountDesignerShell()
    const body = byTest(wrapper, 'designer-body')
    expect(body.attributes('data-left-width')).toBe('280')
    expect(body.attributes('data-right-width')).toBe('300')
    // 320px initial height remains available for Inspector content.
    expect(byTest(wrapper, 'designer-bottom-dock').attributes('style')).toContain('height: 320px')
  })
})
