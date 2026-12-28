import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { hiddenTabs } from '@/core/display/designerViewSettings'
import { closeTool, setFloating } from '@/features/designer/shell/rightDockTools'
import { apiFake } from '@testkit/network/apiFake'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import { line, openDialog, submit } from '@testkit/seed/features/designer/inspector/features/check/checkScreen'
import { handedOffBody } from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { TOP_FLOW_ID, openMenu, openPop, openTopBand, prepareTopBand } from '@testkit/seed/features/designer/top/topBandScreen'
import { rightTabNames, selectRightTab } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

type Item = { attributes: (name: string) => string | undefined; text: () => string }
const checked = (pop: { findAll: (selector: string) => Item[] }, selector: string) =>
  pop.findAll(selector).filter((item) => item.attributes('aria-checked') === 'true').map((item) => item.text().replace(/^[✓●]/, ''))

describe('Window menu', () => {
  it('separates the panel check items from the tab moves, with one active tab per panel', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const pop = await openMenu(wrapper, 'window')
    const panels = pop.findAll('[data-test="designer-menu-panel"]')
    expect(panels.map((item) => item.attributes('role'))).toEqual(Array(4).fill('menuitemcheckbox'))
    expect(checked(pop, '[data-test="designer-menu-panel"]')).toEqual(['좌측 패널', '우측 도구 패널', 'Inspector', '미니맵'])
    expect(panels.every((item) => item.text().startsWith('✓'))).toBe(true)

    // The File row has its own test below.
    const tabs = pop.findAll('[data-test="designer-menu-tab"]').filter((item) => item.attributes('data-tab') !== 'file')
    expect(tabs.map((item) => item.text().replace(/^●/, ''))).toEqual(['프로젝트 탐색기', '팔레트', '대화', 'Git'])
    expect(tabs.map((item) => item.attributes('role'))).toEqual(Array(4).fill('menuitemradio'))
    expect(checked(pop, '[data-test="designer-menu-tab"]')).toEqual(['프로젝트 탐색기', '대화'])
    expect(tabs.filter((item) => item.text().startsWith('●'))).toHaveLength(2)
  })

  it('the Window menu has a File row for the File tool between the project and palette rows', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const pop = await openMenu(wrapper, 'window')
    expect(pop.findAll('[data-test="designer-menu-tab"]').map((item) => item.attributes('data-tab'))).toEqual(['project', 'file', 'palette', 'conversation', 'git'])
  })

  it('hides and shows the left and right panels through the shell layout', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await (await openMenu(wrapper, 'window')).get('[data-panel="left"]').trigger('click')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('true')
    expect(byTest(wrapper, 'designer-body').attributes('data-left-width')).toBe('40')
    expect((await openMenu(wrapper, 'window')).get('[data-panel="left"]').attributes('aria-checked')).toBe('false')

    await openPop(wrapper).get('[data-panel="left"]').trigger('click')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('false')

    await (await openMenu(wrapper, 'window')).get('[data-panel="right"]').trigger('click')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-collapsed')).toBe('true')
    expect(byTest(wrapper, 'designer-body').attributes('data-right-width')).toBe('40')
  })

  it('opens a hidden panel and switches to the tab a tab move names', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await (await openMenu(wrapper, 'window')).get('[data-panel="left"]').trigger('click')
    await (await openMenu(wrapper, 'window')).get('[data-tab="project"]').trigger('click')
    await settle(6)
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-collapsed')).toBe('false')
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')

    await (await openMenu(wrapper, 'window')).get('[data-panel="right"]').trigger('click')
    await (await openMenu(wrapper, 'window')).get('[data-tab="git"]').trigger('click')
    await settle(6)
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-collapsed')).toBe('false')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('git')

    const pop = await openMenu(wrapper, 'window')
    expect(pop.findAll('[data-test="designer-menu-tab"][aria-checked="true"]').map((item) => item.attributes('data-tab'))).toEqual(['project', 'git'])
  })
})

describe('Window menu rows of closed right tools', () => {
  const rightDock = (wrapper: VueWrapper) => byTest(wrapper, 'designer-right-dock')
  const toolWindow = (tool: string) => document.body.querySelector(`[data-test="designer-right-window"][data-tool="${tool}"]`)
  async function close(...tools: ('palette' | 'conversation' | 'git')[]): Promise<void> {
    tools.forEach(closeTool)
    await settle(3)
  }
  async function press(wrapper: VueWrapper, selector: string): Promise<void> {
    await (await openMenu(wrapper, 'window')).get(selector).trigger('click')
    await settle(6)
  }

  it('opens a closed right tab again: its row can be pressed, the tab is on and the folded Dock opens on it', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await close('git')
    await press(wrapper, '[data-panel="right"]')
    expect(rightDock(wrapper).attributes('data-collapsed')).toBe('true')

    expect((await openMenu(wrapper, 'window')).get('[data-tab="git"]').attributes('disabled')).toBeUndefined()
    await press(wrapper, '[data-tab="git"]')
    expect(hiddenTabs.git).toBe(false)
    expect(rightTabNames(wrapper)).toEqual(['대화', '팔레트', 'Git'])
    expect(rightDock(wrapper).attributes('data-collapsed')).toBe('false')
    expect(rightDock(wrapper).attributes('data-tool')).toBe('git')
  })

  it('opens a tool closed while out in a window as a window', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    setFloating('git', true)
    await close('git')
    expect(toolWindow('git')).toBeNull()

    await press(wrapper, '[data-tab="git"]')
    expect(toolWindow('git')).not.toBeNull()
    expect(rightTabNames(wrapper)).toEqual(['대화', '팔레트'])
    expect(rightDock(wrapper).attributes('data-tool')).toBe('conversation')
  })

  it('opens the tool chosen last from the right panel row when every right tab is closed, then folds as before', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await selectRightTab(wrapper, 'Git')
    await close('conversation', 'palette', 'git')
    expect(rightDock(wrapper).attributes('data-collapsed')).toBe('true')

    await press(wrapper, '[data-panel="right"]')
    expect(rightTabNames(wrapper)).toEqual(['Git'])
    expect(rightDock(wrapper).attributes('data-collapsed')).toBe('false')
    expect(rightDock(wrapper).attributes('data-tool')).toBe('git')

    await press(wrapper, '[data-panel="right"]')
    expect(rightDock(wrapper).attributes('data-collapsed')).toBe('true')
    expect(hiddenTabs.git).toBe(false)
  })

  it('opens the first tool whose place is the Dock when the tool chosen last is out in a window', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    setFloating('conversation', true)
    await close('palette', 'git')

    await press(wrapper, '[data-panel="right"]')
    expect(rightTabNames(wrapper)).toEqual(['팔레트'])
    expect(rightDock(wrapper).attributes('data-tool')).toBe('palette')
    expect(toolWindow('conversation')).not.toBeNull()
  })

  it('leaves a closed tool closed when a card asks for it, and a turned-off Project Explorer row unavailable', async () => {
    prepareTopBand()
    const nodeKey = `doc:${TOP_FLOW_ID}.0002-AC`
    const canvas = flowCanvasBody(TOP_FLOW_ID, 'graph')
    const document = { doc_id: `${TOP_FLOW_ID}.0002-AC`, type_code: 'AC', seq: 2, title: '확인', doc_review_status: 'pending_review', status: 'open', supersedes: [] }
    const checkCard = { ...canvas.nodes[1], node_key: nodeKey, kind: 'approval', doc_type: 'AC', title: '확인', document }
    apiFake.on(`GET /api/v1/flows/${TOP_FLOW_ID}/canvas`, apiFake.ok({ ...canvas, nodes: [canvas.nodes[0], checkCard], edges: [] }))
    apiFake.on('POST /api/v1/documents/review_transitions/approve', apiFake.ok(handedOffBody(['a.py'])))
    const wrapper = await openTopBand()
    await close('git')
    await wrapper.get(`[data-test="designer-canvas-node"][data-node-id="${nodeKey}"]`).trigger('click')
    await settle(6)
    // A final approval held by a merge conflict asks for the Git tool.
    await openDialog(wrapper)
    await submit()
    expect(line(wrapper).text()).toContain('Git 패널에서 해결하세요.')
    await settle(6)
    expect(hiddenTabs.git).toBe(true)
    expect(rightTabNames(wrapper)).toEqual(['대화', '팔레트'])

    hiddenTabs.project = true
    await settle(3)
    expect((await openMenu(wrapper, 'window')).get('[data-tab="project"]').attributes('disabled')).toBeDefined()
  })
})
