import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { makeTarget } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { fakeClock } from '@testkit/time/fakeClock'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi
beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

describe('case window presentation', () => {
  it('shows a single read-only revision badge and its reason without repeating the message', async () => {
    ui.target.value = { ...makeTarget(), readOnly: 'revision', viewsLatest: false }
    const w = await ui.render(['case'])
    expect(w.findAll('[data-test="case-readonly"]')).toHaveLength(1)
    const badge = w.get('[data-test="case-readonly"]')
    expect(badge.text()).toContain('읽기 전용')
    expect(badge.attributes('title')).toBe('확정 리비전을 보고 있어 바꿀 수 없습니다')
    expect(w.text()).not.toContain('읽기 전용입니다')
    expect(w.text()).not.toContain('draft 보기에서')
    expect(w.find('[data-test="case-result-reason"]').exists()).toBe(false)
    expect(w.find('[data-test="case-run-reason"]').exists()).toBe(false)
  })

  it.each([['the latest revision', { viewsLatest: true, editLock: null }], ['the revision a run goes on with', { viewsLatest: false, editLock: 'run' as const }]])(
    'has no read-only badge in a revision view of %s; saving, the result and â¶ are not refused for the view', async (_label, view) => {
      ui.target.value = { ...makeTarget(), readOnly: 'revision', ...view }
      const w = await ui.render(['case'])
      expect(w.find('[data-test="case-readonly"]').exists()).toBe(false)
      expect(w.text()).not.toContain('ì½ê¸° ì ì©')
      expect(w.text()).not.toContain('íì  ë¦¬ë¹ì ì ë³´ê³  ìì´')
    },
  )

  it('has no read-only badge in an editable view', async () => {
    const w = await ui.render(['case'])
    expect(w.find('[data-test="case-readonly"]').exists()).toBe(false)
  })

  it.each([['automated', '코드 실행'], ['ai', 'AI 확인'], ['manual', '사람 확인']] as const)(
    'shows the stored check as it is: %s', async (mode, label) => {
      setView(server, { cases: [{ ...fullCases()[0], execution_mode: mode }, fullCases()[1]] })
      const w = await ui.render(['case'])
      const buttons = w.get('[data-test="case-mode"]').findAll('button')
      expect(buttons.map(b => b.text())).toEqual(['코드 실행', 'AI 확인', '사람 확인'])
      expect(buttons.find(b => b.attributes('aria-checked') === 'true')!.text()).toBe(label)
    },
  )

  it('shows the time limit explanation as a tooltip instead of a permanent line', async () => {
    const w = await ui.render(['case'])
    expect(w.find('[data-test="case-timeout-hint"]').exists()).toBe(false)
    expect(w.get('[data-test="case-timeout-field"]').attributes('title')).toContain('1분~30분')
  })
})
