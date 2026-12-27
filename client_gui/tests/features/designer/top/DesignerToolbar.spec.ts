import { describe, expect, it } from 'vitest'
import DesignerMenuBar from '@/features/designer/top/DesignerMenuBar.vue'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import {
  ALL_MENU_TARGETS,
  DESIGNER_ARRANGE_GROUPS,
  type DesignerWindowState,
} from '@/features/designer/top/designerTop'
import { mountApp } from '@testkit/mount/mountApp'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { itemTexts, openMenu, openTopBand, prepareTopBand, toolTexts } from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const WINDOW: DesignerWindowState = {
  panels: { left: true, right: true, inspector: true, minimap: true },
  activeTabs: ['project', 'palette'],
}

describe('DesignerToolbar', () => {
  it('keeps the confirmed tools only, with the zoom shown once and the density radios', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    // The select toggle sits before the arrange menu; the zoom reset, archive, attachments, files and test cases close the band.
    expect(toolTexts(wrapper)).toEqual([
      '실행 취소', '다시 실행', '선택', '정렬 / 배치 ▾', '다음 단계', '전체 실행', '화면 맞춤', '축소', '확대', '원래대로', '아카이브', '첨부파일', '소스', '테스트',
    ])
    expect(byTest(wrapper, 'designer-toolbar').text()).not.toMatch(/노드 추가|연결/)
    // the zoom is one control showing the current zoom.
    expect((byTest(wrapper, 'designer-tool-zoom').element as HTMLSelectElement).selectedOptions[0]?.text).toBe('100%')
    expect(byTest(wrapper, 'designer-toolbar').findAll('output')).toHaveLength(0)
    expect(byTest(wrapper, 'designer-tool-density').findAll('[role="radio"]').map((radio) => radio.attributes('aria-label'))).toEqual([
      '넓게', '보통', '좁게', '자율형',
    ])
  })

  it('offers both run buttons while idle and emits the same commands as the Run menu', async () => {
    const { wrapper: toolbar } = await mountApp(DesignerToolbar, {
      props: { runPhase: 'idle', density: 'normal', zoom: 100, targets: ALL_MENU_TARGETS },
    })
    const buttons = toolbar.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((button) => button.attributes('data-command'))).toEqual(['run.next', 'run.all'])
    expect(buttons.map((button) => button.text())).toEqual(['다음 단계', '전체 실행'])
    expect(buttons.every((button) => button.attributes('disabled') === undefined)).toBe(true)

    const { wrapper: menu } = await mountApp(DesignerMenuBar, {
      props: { runPhase: 'idle', density: 'normal', targets: ALL_MENU_TARGETS, windowState: WINDOW },
    })
    for (const button of buttons) {
      await button.trigger('click')
      await menu.get('[data-menu="run"]').trigger('click')
      const item = menu.get(`[data-command="${button.attributes('data-command')}"]`)
      expect(item.attributes('disabled')).toBeUndefined()
      await item.trigger('click')
    }
    expect(toolbar.emitted('command')).toEqual([['run.next'], ['run.all']])
    expect(menu.emitted('command')).toEqual(toolbar.emitted('command'))
  })

  it('shows the same density in the Toolbar and the View menu', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const chosen = () => byTest(wrapper, 'designer-tool-density').get('[aria-checked="true"]').attributes('data-density')
    expect(chosen()).toBe('normal')

    await byTest(wrapper, 'designer-tool-density').get('[data-density="wide"]').trigger('click')
    expect(chosen()).toBe('wide')

    const pop = await openMenu(wrapper, 'view')
    await pop.get('[data-test="designer-menu-sub"][data-sub="density"]').trigger('click')
    const sub = wrapper.get('[data-test="designer-menu-subpop"][data-sub="density"]')
    expect(sub.get('[aria-checked="true"]').attributes('data-density')).toBe('wide')
    expect(itemTexts(sub)).toEqual(['넓게', '보통', '좁게', '자율형'])

    await sub.get('[data-density="free"]').trigger('click')
    await settle(2)
    expect(wrapper.find('[data-test="designer-menu-pop"]').exists()).toBe(false)
    expect(chosen()).toBe('free')
  })

  // The same alignment / distribution commands in the Toolbar drop-down (with auto-layout after them) and in the Edit
  // menu's alignment / layout submenu, emitted as they are.
  it('lists and emits the same alignment commands in the arrange drop-down and in the Edit menu', async () => {
    const targets = { ...ALL_MENU_TARGETS, selectedCount: 3 }
    const { wrapper: toolbar } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'normal', zoom: 100, targets } })
    expect(toolbar.find('[data-test="designer-arrange-menu"]').exists()).toBe(false)
    await toolbar.get('[data-tool="arrange"]').trigger('click')
    expect(toolbar.get('[data-tool="arrange"]').attributes('aria-expanded')).toBe('true')
    const toolbarItems = toolbar.findAll('[data-test="designer-arrange-item"]')
    expect(toolbarItems.map((item) => item.attributes('data-arrange'))).toEqual([
      ...DESIGNER_ARRANGE_GROUPS.flat(), 'edit.auto-layout-horizontal', 'edit.auto-layout-vertical',
    ])
    expect(toolbarItems.map((item) => item.text())).toEqual([
      '왼쪽 정렬', '가로 가운데 정렬', '오른쪽 정렬', '위쪽 정렬', '세로 가운데 정렬', '아래쪽 정렬', '가로 균등 분배', '세로 균등 분배', '가로 자동정렬', '세로 자동정렬',
    ])
    await toolbar.get('[data-arrange="edit.align-left"]').trigger('click')
    expect(toolbar.emitted('command')).toEqual([['edit.align-left']])
    expect(toolbar.find('[data-test="designer-arrange-menu"]').exists()).toBe(false)

    const { wrapper: menubar } = await mountApp(DesignerMenuBar, { props: { runPhase: 'idle', density: 'normal', windowState: WINDOW, targets } })
    await menubar.get('[data-menu="edit"]').trigger('click')
    await menubar.get('[data-sub="arrange"]').trigger('click')
    const sub = menubar.get('[data-test="designer-menu-subpop"][data-sub="arrange"]')
    expect(sub.findAll('[data-command]').map((item) => item.attributes('data-command'))).toEqual([
      ...DESIGNER_ARRANGE_GROUPS.flat(), 'edit.auto-layout-horizontal', 'edit.auto-layout-vertical',
    ])
    await sub.get('[data-command="edit.align-left"]').trigger('click')
    expect(menubar.emitted('command')).toEqual([['edit.align-left']])
  })

  it('puts the archive button right after the density radios, keeps the idle run buttons and emits once', async () => {
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'free', zoom: 100, canArchive: true } })
    const button = wrapper.get('[data-test="designer-tool-archive"]')
    const density = wrapper.get('[data-test="designer-tool-density"]').element
    expect(density.parentElement!.nextElementSibling).toBe(button.element.parentElement)
    expect(wrapper.findAll('button.designer-tool').map((tool) => tool.text())).toEqual([
      '실행 취소', '다시 실행', '선택', '정렬 / 배치 ▾', '다음 단계', '전체 실행', '화면 맞춤', '축소', '확대', '원래대로', '아카이브', '첨부파일', '소스', '테스트',
    ])
    expect(wrapper.findAll('[data-test="designer-tool-run"]')).toHaveLength(2)
    await button.trigger('click')
    expect(wrapper.emitted('archive')).toEqual([[]])
    await wrapper.setProps({ archiveBusy: true })
    expect((button.element as HTMLButtonElement).disabled).toBe(true)
    await button.trigger('click')
    expect(wrapper.emitted('archive')).toHaveLength(1)
  })

  it('keeps the reason the archive button is off in its title, with no standing label', async () => {
    const { wrapper } = await mountApp(DesignerToolbar, {
      props: { runPhase: 'idle', density: 'free', zoom: 100, canArchive: false, archiveReason: '확인 처리 작업이 남아 있습니다.' },
    })
    const button = wrapper.get('[data-test="designer-tool-archive"]')
    expect((button.element as HTMLButtonElement).disabled).toBe(true)
    expect(button.attributes('title')).toBe('확인 처리 작업이 남아 있습니다.')
    expect(button.text()).toBe('아카이브')
  })

  // [첨부파일] and [소스] open different things (the Flow's attachments vs its source tree): the labels share no word
  // and each tooltip says what is inside instead of repeating the label.
  it('names the source tree button apart from the attachments button, with tooltips saying what each opens', async () => {
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'free', zoom: 100 } })
    const attachments = wrapper.get('[data-test="flow-attachments-open"]')
    const source = wrapper.get('[data-test="flow-files-open"]')
    expect([attachments.text(), source.text()]).toEqual(['첨부파일', '소스'])
    expect(attachments.attributes('title')).toBe('이 플로우의 첨부파일·테스트 증빙')
    expect(source.attributes('title')).toBe('이 플로우의 소스 파일 보기')
  })

  it('asks for the test case window and is lit while it is open', async () => {
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'free', zoom: 100 } })
    const tests = wrapper.get('[data-test="flow-test-cases-open"]')
    expect(tests.attributes('data-state')).toBe('off')
    await tests.trigger('click')
    expect(wrapper.emitted('command')).toEqual([['view.test-cases']])
    await wrapper.setProps({ testCasesOpen: true })
    expect(tests.attributes('data-state')).toBe('on')
    await wrapper.setProps({ testCasesBusy: true })
    expect((tests.element as HTMLButtonElement).disabled).toBe(true)
    await wrapper.setProps({ testCasesBusy: false })
    expect((tests.element as HTMLButtonElement).disabled).toBe(false)
    await wrapper.setProps({ disabled: true })
    expect((tests.element as HTMLButtonElement).disabled).toBe(true)
  })
})
