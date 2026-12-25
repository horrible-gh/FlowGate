import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import en from '@/app/i18n/en.ts'
import ja from '@/app/i18n/ja.ts'
import ko from '@/app/i18n/ko.ts'
import DesignerRightDock from '@/features/designer/shell/DesignerRightDock.vue'
import { DESIGNER_RIGHT_TOOLS } from '@/features/designer/shell/designerLayout'
import { DOCK_FLOW, mountRightDock, prepareRightDock } from '@testkit/seed/features/designer/shell/rightDockScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  prepareRightDock()
})

const byTest = (wrapper: VueWrapper, test: string) => wrapper.get(`[data-test="${test}"]`)
const tabs = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-right-tool-tabs"] [role="tab"]')
const isShown = (element: Element) => (element as HTMLElement).style.display !== 'none'

async function selectTool(wrapper: VueWrapper, label: string): Promise<void> {
  const tab = tabs(wrapper).find((candidate) => candidate.text() === label)
  if (!tab) throw new Error(`tab not rendered: ${label}`)
  await tab.trigger('click')
  await settle()
}

describe('right Dock tabs', () => {
  it('shows one tab row in the order Conversation, Palette, Git with the real Palette and no placeholder', async () => {
    const { wrapper } = await mountRightDock('palette')

    expect(tabs(wrapper).map((tab) => tab.text())).toEqual(['대화', '팔레트', 'Git'])
    // The icons are decoration: they never change the text or the accessible name of a tab.
    for (const tab of tabs(wrapper)) {
      expect(tab.findAll('svg')).toHaveLength(1)
      expect(tab.get('svg').attributes('aria-hidden')).toBe('true')
      expect(tab.get('svg').attributes('width')).toBe('14')
      expect(tab.find('svg path, svg rect, svg circle').exists()).toBe(true)
      expect(tab.get('.designer-right-tab-label').text()).toBe(tab.text())
    }
    expect(wrapper.get('[data-test="designer-right-tool-tabs"] [aria-selected="true"]').text()).toBe('팔레트')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('palette')
    expect(byTest(wrapper, 'designer-right-pane-palette').find('[data-test="designer-palette"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="designer-palette-section"]').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
    // The Conversation and Git parts are not made before their tab is first shown.
    expect(wrapper.find('[data-test="conversation-panel"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-git-panel"]').exists()).toBe(false)
  })

  it('draws coloured vector icons and keeps the Git branch through tab selection', async () => {
    const { wrapper } = await mountRightDock('palette')
    const [conversation, palette, git] = tabs(wrapper).map((tab) => tab.get('svg'))

    const paintColors = palette.findAll('circle').map((dot) => dot.attributes('fill'))
    expect(new Set(paintColors).size).toBeGreaterThanOrEqual(4)
    expect(palette.get('path').attributes('fill')).toMatch(/^#[0-9a-f]{6}$/i)
    expect(conversation.get('path').attributes('fill')).toMatch(/^#[0-9a-f]{6}$/i)
    expect(conversation.findAll('circle')).toHaveLength(3)
    expect(git.get('path').attributes('d')).toBe('M4 5v6m8-6v1a3 3 0 0 1-3 3H7a3 3 0 0 0-3 3')
    expect(git.findAll('circle').map((dot) => ['cx', 'cy', 'r'].map((attribute) => dot.attributes(attribute))))
      .toEqual([['4', '3', '2'], ['12', '3', '2'], ['4', '13', '2']])

    for (const [index, label] of ['대화', '팔레트', 'Git'].entries()) {
      await selectTool(wrapper, label)
      expect(tabs(wrapper).map((tab) => tab.attributes('aria-selected'))).toEqual(
        [0, 1, 2].map((position) => String(position === index)),
      )
      for (const tab of tabs(wrapper)) {
        const icon = tab.get('svg')
        expect(icon.attributes('focusable')).toBe('false')
        expect(icon.find('text, image, foreignObject, use').exists()).toBe(false)
        expect(icon.text()).toBe('')
      }
    }
  })

  it('passes the Palette selection to the Shell and shows a cancelled placement as not selected', async () => {
    const target = reactive<Record<string, unknown>>({ selectedPaletteId: null })
    const { wrapper } = await mountRightDock('palette', target)
    const card = wrapper.get('[data-test="designer-palette-item"][data-item-id="task"]')

    await card.trigger('click')
    const selected = wrapper.findComponent(DesignerRightDock).emitted('palette-select')?.at(-1)?.[0] as { itemId: string }
    expect(selected.itemId).toBe('task')

    target.selectedPaletteId = selected.itemId
    await settle()
    expect(card.attributes('aria-pressed')).toBe('true')
    target.selectedPaletteId = null
    await settle()
    expect(card.attributes('aria-pressed')).toBe('false')
  })

  it('makes each part when its tab is first shown and only hides it afterwards', async () => {
    const { wrapper } = await mountRightDock('palette')
    const paletteElement = byTest(wrapper, 'designer-palette').element

    await selectTool(wrapper, '대화')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('conversation')
    expect(isShown(byTest(wrapper, 'designer-right-pane-conversation').element)).toBe(true)
    expect(isShown(byTest(wrapper, 'designer-right-pane-palette').element)).toBe(false)
    const conversationElement = byTest(wrapper, 'conversation-panel').element

    await selectTool(wrapper, 'Git')
    expect(isShown(byTest(wrapper, 'designer-right-pane-git').element)).toBe(true)
    expect(isShown(byTest(wrapper, 'designer-right-pane-conversation').element)).toBe(false)

    await selectTool(wrapper, '팔레트')
    expect(byTest(wrapper, 'designer-palette').element).toBe(paletteElement)
    await selectTool(wrapper, '대화')
    expect(byTest(wrapper, 'conversation-panel').element).toBe(conversationElement)
    // Git stays made while hidden, and is told it is not the part shown.
    expect(byTest(wrapper, 'designer-git-panel').attributes('data-active')).toBe('false')
  })

  it('makes the Git part when the Git station is asked for, without showing its tab, and passes on that it opened', async () => {
    const target = reactive<Record<string, unknown>>({ gitStationRequest: 0 })
    const { wrapper } = await mountRightDock('conversation', target)
    expect(wrapper.find('[data-test="designer-git-panel"]').exists()).toBe(false)

    target.gitStationRequest = 1
    await settle()
    const git = byTest(wrapper, 'designer-git-panel')
    expect(git.attributes('station-request')).toBe('1')
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('conversation')

    await git.trigger('click')
    expect(wrapper.findComponent(DesignerRightDock).emitted('git-station-open')).toEqual([[true]])
  })

  it('hands the Conversation and Git parts the current Project and the active Flow', async () => {
    const target = reactive<Record<string, unknown>>({ activeFlow: DOCK_FLOW })
    const { wrapper } = await mountRightDock('conversation', target)
    expect(byTest(wrapper, 'conversation-panel').attributes('data-project')).toBe('flowgate')
    expect(byTest(wrapper, 'conversation-panel').attributes('data-group')).toBe(DOCK_FLOW.groupId)

    await selectTool(wrapper, 'Git')
    const git = byTest(wrapper, 'designer-git-panel')
    expect(git.attributes('data-project')).toBe('flowgate')
    expect(git.attributes('data-group')).toBe(DOCK_FLOW.groupId)
    expect(git.attributes('data-active')).toBe('true')

    target.activeFlow = null
    await settle()
    expect(byTest(wrapper, 'designer-git-panel').attributes('data-group')).toBe('')
    expect(byTest(wrapper, 'conversation-panel').attributes('data-group')).toBe('')
  })

  it('keeps the chosen tool and the parts already made while the Dock is collapsed', async () => {
    const target = reactive<Record<string, unknown>>({ collapsed: false })
    const { wrapper } = await mountRightDock('git', target)

    target.collapsed = true
    await settle()
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-collapsed')).toBe('true')
    expect(isShown(byTest(wrapper, 'designer-right-header').element)).toBe(false)
    expect(isShown(byTest(wrapper, 'designer-right-body').element)).toBe(false)
    expect(byTest(wrapper, 'designer-git-panel').attributes('data-active')).toBe('false')

    target.collapsed = false
    await settle()
    expect(byTest(wrapper, 'designer-right-dock').attributes('data-tool')).toBe('git')
    expect(byTest(wrapper, 'designer-git-panel').attributes('data-active')).toBe('true')
  })
})

describe('right Dock texts', () => {
  const dictionaries = { ko, en, ja }

  it.each(['ko', 'en', 'ja'] as const)('%s has a label for every tool and no leftover placeholder strings', (locale) => {
    const shell = (dictionaries[locale] as unknown as { designer: { shell: Record<string, unknown> } }).designer.shell
    for (const tool of DESIGNER_RIGHT_TOOLS) expect(shell[`tool_${tool}`], tool).toBeTruthy()
    expect(shell.tool_tabs_label).toBeTruthy()
    expect(shell).not.toHaveProperty('right_label')
    expect(shell).not.toHaveProperty('right_parts')
  })
})
