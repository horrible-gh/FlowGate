import { describe, expect, it } from 'vitest'
import DesignerMenuBar from '@/features/designer/top/DesignerMenuBar.vue'
import { DESIGNER_MENUS, type DesignerWindowState } from '@/features/designer/top/designerTop'
import { mountApp } from '@testkit/mount/mountApp'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  clickOutside,
  itemTexts,
  menuTitle,
  openMenu,
  openPop,
  openTopBand,
  prepareTopBand,
} from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const WINDOW: DesignerWindowState = {
  panels: { left: true, right: true, inspector: true, minimap: true },
  activeTabs: ['project', 'palette'],
}

describe('DesignerMenuBar', () => {
  it('holds Project, Group and Flow with their recent submenus and the Designer close in the File menu, and no Save', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const pop = await openMenu(wrapper, 'file')
    const top = pop.findAll('.designer-menu-item').filter((item) => item.element.closest('[role="menu"]') === pop.element)
    expect(top.map((item) => item.text().replace('›', '').trim())).toEqual([
      '새 프로젝트', '프로젝트 열기…', '최근 프로젝트', '프로젝트 닫기',
      '새 그룹', '그룹 열기…', '최근 그룹', '그룹 닫기',
      '새 플로우', '플로우 열기…', '최근 플로우', '플로우 닫기',
      '환경설정…', '디자이너 닫기',
    ])
    expect(pop.text()).not.toMatch(/저장/)
    expect(pop.findAll('[role="separator"]')).toHaveLength(3)

    // The recent submenus list what was opened: the Flow named Canvas of the first Group of Alpha.
    pop.get('[data-test="designer-menu-sub"][data-sub="recent-flow"]').element.parentElement!.dispatchEvent(new MouseEvent('mouseenter'))
    await settle(2)
    expect(wrapper.findAll('[data-test="designer-menu-subpop"]')).toHaveLength(1)
    const sub = wrapper.get('[data-test="designer-menu-subpop"][data-sub="recent-flow"]')
    expect(sub.findAll('[data-test="designer-menu-recent"]').map((item) => [item.attributes('data-id'), item.text()])).toEqual([['p.ui.0002', 'Canvas']])
    expect(sub.find('[data-test="designer-menu-recent-empty"]').exists()).toBe(false)
  })

  it('holds the confirmed items in the Edit, Run, View and Help menus', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    // alignment / layout is a submenu (›) of the alignment / distribution commands.
    expect(itemTexts(await openMenu(wrapper, 'edit')).map((text) => text.replace('›', '').trim())).toEqual([
      '실행 취소', '다시 실행', '잘라내기', '복사', '붙여넣기', '삭제', '정렬 / 배치', '전체 선택',
    ])
    expect(itemTexts(await openMenu(wrapper, 'run'))).toEqual(['다음 단계 실행', '전체 실행', '실행 중지', '재실행', '플로우 검증'])
    expect(itemTexts(await openMenu(wrapper, 'view')).map((text) => text.replace('›', '').trim())).toEqual([
      '화면 맞춤', '확대', '축소', '100%', '배치 밀도',
    ])
    expect(itemTexts(await openMenu(wrapper, 'help'))).toEqual(['단축키', '사용 가이드', 'FlowGate 정보'])
  })

  it('shows no shortcut text in any menu, the search or the Toolbar', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const shortcut = /Ctrl|Shift|Alt\+|F5|Del\b|⌘/
    for (const menu of DESIGNER_MENUS) {
      const pop = await openMenu(wrapper, menu.key)
      expect(pop.text(), menu.key).not.toMatch(shortcut)
    }
    await byTest(wrapper, 'designer-search-input').trigger('focus')
    expect(byTest(wrapper, 'designer-top').text()).not.toMatch(shortcut)
  })

  it('opens on a click, switches on a hover while open, and closes on a choice, Escape or a press outside', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await menuTitle(wrapper, 'file').trigger('mouseenter')
    expect(openPop(wrapper).exists()).toBe(false)

    await menuTitle(wrapper, 'file').trigger('click')
    expect(openPop(wrapper).attributes('data-menu')).toBe('file')
    expect(menuTitle(wrapper, 'file').attributes('aria-expanded')).toBe('true')

    await menuTitle(wrapper, 'edit').trigger('mouseenter')
    expect(openPop(wrapper).attributes('data-menu')).toBe('edit')
    expect(menuTitle(wrapper, 'file').attributes('aria-expanded')).toBe('false')

    // Copy waits for a selected card; selecting all is a choice that is always open in a Flow.
    await openPop(wrapper).get('[data-command="edit.select-all"]').trigger('click')
    expect(openPop(wrapper).exists()).toBe(false)

    await menuTitle(wrapper, 'help').trigger('click')
    await openPop(wrapper).get('[data-command="help.guide"]').trigger('keydown', { key: 'Escape' })
    expect(openPop(wrapper).exists()).toBe(false)

    await menuTitle(wrapper, 'view').trigger('click')
    await clickOutside()
    expect(openPop(wrapper).exists()).toBe(false)

    await menuTitle(wrapper, 'run').trigger('click')
    await menuTitle(wrapper, 'run').trigger('click')
    expect(openPop(wrapper).exists()).toBe(false)
  })

  it('moves between menus and items with the arrow keys', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    await menuTitle(wrapper, 'file').trigger('keydown', { key: 'ArrowDown' })
    await settle(2)
    expect(openPop(wrapper).attributes('data-menu')).toBe('file')
    expect(document.activeElement?.getAttribute('data-command')).toBe('project.new')

    await openPop(wrapper).get('[data-command="project.new"]').trigger('keydown', { key: 'ArrowDown' })
    expect(document.activeElement?.getAttribute('data-command')).toBe('project.open')

    await openPop(wrapper).get('[data-command="project.open"]').trigger('keydown', { key: 'ArrowRight' })
    await settle(2)
    expect(openPop(wrapper).attributes('data-menu')).toBe('edit')
    // No edit history and no selected card yet: every command up to the alignment / layout submenu is off, so the focus
    // lands on that submenu, the first item that can be chosen.
    for (const command of ['edit.undo', 'edit.redo', 'edit.cut', 'edit.copy', 'edit.paste', 'edit.delete']) {
      expect(openPop(wrapper).get(`[data-command="${command}"]`).attributes('disabled')).toBeDefined()
    }
    expect(document.activeElement?.getAttribute('data-sub')).toBe('arrange')
  })

  it('marks the two help pages, not the version window, as opening a new tab', async () => {
    const { wrapper } = await mountApp(DesignerMenuBar, { props: { runPhase: 'idle', density: 'normal', windowState: WINDOW } })
    await wrapper.get('[data-menu="help"]').trigger('click')
    const items = wrapper.findAll('[data-test="designer-menu-item"]')
    expect(items.map((item) => [item.attributes('data-command'), item.find('.designer-menu-external').exists()]))
      .toEqual([['help.shortcuts', true], ['help.guide', true], ['help.about', false]])
  })

  it('emits every command, panel, tab and density choice as an event', async () => {
    const { wrapper } = await mountApp(DesignerMenuBar, { props: { runPhase: 'idle', density: 'normal', windowState: WINDOW } })
    await wrapper.get('[data-menu="file"]').trigger('click')
    await wrapper.get('[data-command="flow.open"]').trigger('click')
    await wrapper.get('[data-menu="window"]').trigger('click')
    await wrapper.get('[data-panel="minimap"]').trigger('click')
    await wrapper.get('[data-menu="window"]').trigger('click')
    await wrapper.get('[data-tab="conversation"]').trigger('click')
    await wrapper.get('[data-menu="view"]').trigger('click')
    await wrapper.get('[data-sub="density"]').trigger('click')
    await wrapper.get('[data-density="wide"]').trigger('click')

    expect(wrapper.emitted('command')).toEqual([['flow.open']])
    expect(wrapper.emitted('toggle-panel')).toEqual([['minimap']])
    expect(wrapper.emitted('show-tab')).toEqual([['conversation']])
    expect(wrapper.emitted('update:density')).toEqual([['wide']])
  })

  it('lists the recent entries it is given and emits the one chosen as open-recent', async () => {
    const { wrapper } = await mountApp(DesignerMenuBar, {
      props: {
        runPhase: 'idle',
        density: 'normal',
        windowState: WINDOW,
        recent: { project: [], group: [], flow: [{ id: 'p.ui.0002', name: 'Canvas' }] },
      },
    })
    await wrapper.get('[data-menu="file"]').trigger('click')
    await wrapper.get('[data-sub="recent-flow"]').trigger('click')
    await wrapper.get('[data-test="designer-menu-recent"][data-id="p.ui.0002"]').trigger('click')
    expect(wrapper.emitted('open-recent')).toEqual([[{ kind: 'flow', id: 'p.ui.0002' }]])
  })
})
