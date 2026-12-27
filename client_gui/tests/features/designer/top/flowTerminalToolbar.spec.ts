import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import { flowTerminalUi } from '@/features/designer/flowTerminal/state'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { NOT_ADMIN, status } from '@testkit/seed/features/designer/flowTerminal/terminalFixtures'

beforeEach(() => {
  flowTerminalUi.status = null
  flowTerminalUi.currentOpen = false
  flowTerminalUi.open = null
})

async function mountToolbar(locale: 'ko' | 'en' = 'ko'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(DesignerToolbar, {
    props: { runPhase: 'idle', density: 'free', zoom: 100 }, locale,
  })
  return wrapper
}

const buttonOf = (w: VueWrapper) => w.find('[data-test="flow-terminal-open"]')

describe('toolbar terminal button', () => {
  it('is not drawn at all for a non-admin (no gap) or before the status is known', async () => {
    const w = await mountToolbar()
    expect(buttonOf(w).exists()).toBe(false)
    flowTerminalUi.status = NOT_ADMIN
    await settle()
    expect(buttonOf(w).exists()).toBe(false)
    // Non-admins see the attachments, files and test case buttons, with no terminal or placeholder between them.
    const group = w.get('[data-test="flow-attachments-open"]').element.parentElement!
    expect([...group.children].map(el => el.getAttribute('data-test'))).toEqual(['flow-attachments-open', 'flow-files-open', 'flow-test-cases-open'])
  })

  it('sits right after the attachments button in the same group, with the same shape', async () => {
    flowTerminalUi.status = status()
    const w = await mountToolbar()
    await settle()
    const attachment = w.get('[data-test="flow-attachments-open"]').element
    expect(attachment.nextElementSibling).toBe(buttonOf(w).element)
    expect(buttonOf(w).element.nextElementSibling).toBe(w.get('[data-test="flow-files-open"]').element)
    expect(buttonOf(w).classes()).toEqual(expect.arrayContaining(['designer-tool', 'designer-tool-attachment']))
    expect(buttonOf(w).find('svg').exists()).toBe(true)
    expect(buttonOf(w).find('span').text()).toBe('터미널')
  })

  it('is always drawn for an administrator: no setting to turn on', async () => {
    // Even a leftover off value from an older server is ignored.
    flowTerminalUi.status = status({ enabled: false })
    const w = await mountToolbar()
    await settle()
    expect(buttonOf(w).exists()).toBe(true)
  })

  it('opens the terminal (view.terminal) and is lit with a dot while the window is open', async () => {
    flowTerminalUi.status = status()
    const w = await mountToolbar()
    await settle()
    expect(buttonOf(w).classes()).not.toContain('has-window')
    expect(w.find('[data-test="flow-terminal-dot"]').exists()).toBe(false)
    await buttonOf(w).trigger('click')
    expect(w.emitted('command')).toEqual([['view.terminal']])
    flowTerminalUi.currentOpen = true
    await settle()
    expect(buttonOf(w).classes()).toContain('has-window')
    expect(w.find('[data-test="flow-terminal-dot"]').exists()).toBe(true)
  })

  it('speaks English too', async () => {
    flowTerminalUi.status = status()
    const w = await mountToolbar('en')
    await settle()
    expect(buttonOf(w).find('span').text()).toBe('Terminal')
    expect(buttonOf(w).attributes('title')).toBe('Terminal')
  })
})
