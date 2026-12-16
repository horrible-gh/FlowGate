import { describe, expect, it } from 'vitest'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { openTopBand, prepareTopBand } from '@testkit/seed/features/designer/top/topBandScreen'

describe('DesignerTop', () => {
  it('stacks the Header, the Menu Bar and the Toolbar inside the Top container, above the Body', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const shell = byTest(wrapper, 'designer-shell').element
    // The taskbar closes the shell below the Body.
    expect([...shell.children].map((child) => child.getAttribute('data-test')).filter((test) => test?.match(/^designer-(top|body|taskbar)$/))).toEqual([
      'designer-top',
      'designer-body',
      'designer-taskbar',
    ])
    expect([...byTest(wrapper, 'designer-top').element.children].map((child) => child.getAttribute('data-test'))).toEqual([
      'designer-header',
      'designer-menubar',
      'designer-toolbar',
    ])
    expect(byTest(wrapper, 'designer-top').find('[data-test^="designer-placeholder-"]').exists()).toBe(false)
  })

  it('has the six menus in order and no AI menu', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    expect(wrapper.findAll('[data-test="designer-menu"]').map((menu) => menu.text())).toEqual(['파일', '편집', '실행', '보기', '창', '도움말'])
    expect(byTest(wrapper, 'designer-menubar').text()).not.toContain('AI')
  })
})
