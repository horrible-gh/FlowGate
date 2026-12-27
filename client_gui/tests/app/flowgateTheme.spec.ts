import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const BAR = '[data-test="designer-taskbar"]'
const SETTINGS = 'GET /api/v1/me/ui-settings'
const saved = (style: string) => apiFake.ok({ settings: { designer_taskbar_style: style } })
/** The style the taskbar is drawn in, and whether the FlowGate colours are on. */
const drawn = () => [document.querySelector(BAR)?.getAttribute('data-taskbar-style') ?? null, document.documentElement.hasAttribute('data-flowgate-theme')]

beforeAll(async () => {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index'), import('@/features/designer'), import('@/features/settings')])
})

beforeEach(() => { startShellSession() })

async function openDesigner() {
  const opened = await openShellAt('/designer', { designer: true })
  await waitForDesignerShell(opened.wrapper)
  await waitUntil(() => opened.wrapper.find(BAR).exists())
  return opened
}

describe('the FlowGate theme in the real App', () => {
  it('draws no style until the saved one is read, then has its colours on only in FlowGate and only in the workspace', async () => {
    const answer = apiFake.hold()
    apiFake.on(SETTINGS, answer.reply)
    const { wrapper, router } = await openDesigner()
    expect(drawn()).toEqual([null, false])
    expect(wrapper.get(BAR).classes()).toContain('is-waiting')

    answer.release(saved('modern'))
    await waitUntil(() => drawn()[0] !== null)
    expect(drawn()).toEqual(['modern', false])

    const { modelessStyle } = await import('@/core/overlay/modelessRegistry')
    for (const [style, on] of [['flowgate', true], ['dock', false], ['flowgate', true]] as const) {
      modelessStyle.value = style
      await settle(1)
      expect(drawn()).toEqual([style, on])
    }
    await router.push('/')
    await waitUntil(() => !wrapper.find(BAR).exists())
    expect(drawn()).toEqual([null, false])
  })

  it('draws the default when the read takes too long, and still takes a late answer', async () => {
    const clock = fakeClock()
    const answer = apiFake.hold()
    apiFake.on(SETTINGS, answer.reply)
    await openDesigner()
    expect(drawn()).toEqual([null, false])
    await clock.advance(1600)
    expect(drawn()).toEqual(['flowgate', true])
    answer.release(saved('classic'))
    await waitUntil(() => drawn()[0] === 'classic')
    expect(drawn()).toEqual(['classic', false])
  })
})
