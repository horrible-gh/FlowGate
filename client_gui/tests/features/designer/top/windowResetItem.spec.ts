import { describe, expect, it } from 'vitest'
import DesignerMenuBar from '@/features/designer/top/DesignerMenuBar.vue'
import { DESIGNER_MENUS } from '@/features/designer/top/designerTop'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

describe('the Window menu item that resets the layout', () => {
  it('is the last item of the Window menu, under a separator', () => {
    const entries = DESIGNER_MENUS.find((menu) => menu.key === 'window')!.entries
    expect(entries.at(-1)).toEqual({ kind: 'command', command: 'window.reset-layout', label: 'window_reset_layout' })
    expect(entries.at(-2)).toEqual({ kind: 'separator' })
  })

  it.each([['ko', '창 배치 초기화'], ['en', 'Reset Window Layout'], ['ja', 'ウィンドウ配置をリセット']] as const)('%s label', async (locale, label) => {
    const { wrapper } = await mountApp(DesignerMenuBar, {
      props: {
        runPhase: 'idle',
        density: 'normal',
        windowState: { panels: { left: true, right: true, inspector: true, minimap: true }, activeTabs: ['project'] },
      },
      locale,
    })
    await wrapper.get('[data-test="designer-menu"][data-menu="window"]').trigger('click')
    await settle()
    const items = wrapper.findAll('[data-test="designer-menu-pop"][data-menu="window"] [data-command="window.reset-layout"]')
    expect(items).toHaveLength(1)
    expect(items[0].text()).toBe(label)
  })
})
