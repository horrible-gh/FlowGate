import { describe, expect, it } from 'vitest'
import GitConnectWindow from '@/features/git/GitConnectWindow.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { click, modelessButton, q, typeInto } from '@testkit/seed/features/git/gitPanelScreen'
import { settle } from '@testkit/time/settle'

// A made-up token: it is typed, and the specs check that closing or minimizing never keeps it.
const TYPED = 'typed-token-value'
const GIT_URL = 'https://github.com/org/repo.git'

/** What jsdom measures for the window: the box the fitting code reads, and the titlebar alone while minimized. */
const TITLEBAR = { left: 10, top: 15, width: 355, height: 40 }
const FULL = { left: 10, top: 15, width: 355, height: 360 }

const CONTROLS = [
  'git-connect-remote',
  'git-connect-provider',
  'git-connect-username',
  'git-connect-secret',
  'git-connect-branch',
  'git-connect-test',
  'git-connect-cancel',
  'git-connect-submit',
]

async function mountWindow(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(GitConnectWindow, { props: { open: true, ...props } })
  await settle()
  return wrapper
}

const panel = () => document.body.querySelector<HTMLElement>('.ui-modeless-panel') as HTMLElement

describe('the connect window minimize, close and token', () => {
  it('minimize hides the body and shows the restore line; restore brings it back', async () => {
    const w = await mountWindow()
    modelessButton('minimize')?.click()
    await settle()
    expect(w.emitted('update:minimized')).toEqual([[true]])
    expect(q('git-connect-restore')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('⑂ Git 연결 창 복원')
    expect((q('git-connect-window')?.parentElement as HTMLElement).style.display).toBe('none')
    await click('git-connect-restore')
    expect(w.emitted('update:minimized')).toEqual([[true], [false]])
    expect(q('git-connect-restore')).toBeNull()
    expect((q('git-connect-window')?.parentElement as HTMLElement).style.display).toBe('')
  })

  it('follows a minimized prop from outside', async () => {
    const w = await mountWindow({ minimized: true })
    expect(q('git-connect-restore')).not.toBeNull()
    await w.setProps({ minimized: false })
    expect(q('git-connect-restore')).toBeNull()
  })

  it('cancel empties the token and everything typed', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-remote', GIT_URL)
    await typeInto('git-connect-secret', TYPED)
    await click('git-connect-cancel')
    expect(w.emitted('cancel')).toHaveLength(1)
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe('')
  })

  it('the close button and Esc close the window and empty the token', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-secret', TYPED)
    modelessButton('close')?.click()
    await settle()
    expect(w.emitted('close')).toHaveLength(1)
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
    await typeInto('git-connect-secret', TYPED)
    document.body.querySelector('.ui-modeless-panel')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(w.emitted('close')).toHaveLength(2)
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
  })

  it('closing and opening again starts without the token', async () => {
    const w = await mountWindow()
    await typeInto('git-connect-secret', TYPED)
    await w.setProps({ open: false })
    await w.setProps({ open: true })
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
  })

  it('the typed token is not written into the page markup', async () => {
    await mountWindow()
    await typeInto('git-connect-remote', GIT_URL)
    await typeInto('git-connect-secret', TYPED)
    await click('git-connect-test')
    expect(document.body.innerHTML).not.toContain(TYPED)
  })
})

describe('the connect window fits the viewport', () => {
  it('a wide viewport keeps the placement: 500px wide, 30px off the right edge', async () => {
    viewportSize(1280, 800)
    await mountWindow()
    expect(panel().style.width).toBe('500px')
    expect(panel().style.left).toBe('750px')
    expect(panel().style.top).toBe('180px')
    expect(panel().style.height).toBe('360px')
  })

  it('a 375px viewport gives 355px wide, 10px off each side; minimize and restore keep it and every control', async () => {
    viewportSize(375, 667)
    const w = await mountWindow({ open: false })
    await w.setProps({ open: true })
    expect(panel().style.width).toBe('355px')
    expect(panel().style.left).toBe('10px')
    expect(panel().style.top).toBe('15px')
    modelessButton('minimize')?.click()
    await settle()
    expect(panel().style.width).toBe('355px')
    expect(panel().style.left).toBe('10px')
    await click('git-connect-restore')
    expect(panel().style.width).toBe('355px')
    expect(panel().style.left).toBe('10px')
    expect(modelessButton('minimize')).not.toBeNull()
    expect(modelessButton('close')).not.toBeNull()
    for (const sel of CONTROLS) expect(q<HTMLInputElement>(sel)?.disabled, sel).toBe(false)
  })

  it('a narrowing viewport fits the window again, keeping what was typed and the focused field', async () => {
    viewportSize(1280, 800)
    await mountWindow()
    await typeInto('git-connect-remote', GIT_URL)
    await typeInto('git-connect-secret', TYPED)
    q('git-connect-remote')?.focus()
    const before = panel()
    // jsdom lays nothing out: the window's box is the 1280px place it was opened at.
    elementSize(before, { left: 750, top: 180, width: 500, height: 360 })
    viewportSize(375, 667)
    window.dispatchEvent(new Event('resize'))
    await settle()
    expect(panel()).not.toBe(before)
    expect(panel().style.width).toBe('355px')
    expect(panel().style.left).toBe('10px')
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe(GIT_URL)
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe(TYPED)
    expect((document.activeElement as HTMLElement | null)?.dataset.test).toBe('git-connect-remote')
  })

  it('stays minimized when it is fitted again', async () => {
    viewportSize(1280, 800)
    const w = await mountWindow()
    modelessButton('minimize')?.click()
    await settle()
    elementSize(panel(), { left: 750, top: 180, width: 500, height: 40 })
    viewportSize(375, 667)
    window.dispatchEvent(new Event('resize'))
    await settle()
    expect(panel().style.width).toBe('355px')
    expect(q('git-connect-restore')).not.toBeNull()
    await click('git-connect-restore')
    expect(w.emitted('update:minimized')).toEqual([[true], [false]])
    for (const sel of CONTROLS) expect(q(sel), sel).not.toBeNull()
  })

  it('minimized while only the height shrinks: restoring fits the full window on screen again', async () => {
    viewportSize(375, 667)
    const w = await mountWindow({ open: false })
    await w.setProps({ open: true })
    await typeInto('git-connect-remote', GIT_URL)
    await typeInto('git-connect-secret', TYPED)
    modelessButton('minimize')?.click()
    await settle()
    const minimized = panel()
    // A minimized window is only its titlebar.
    elementSize(HTMLElement.prototype, TITLEBAR)
    viewportSize(375, 300)
    window.dispatchEvent(new Event('resize'))
    await settle()
    // Only the titlebar is on screen while minimized; nothing to fit yet.
    expect(panel()).toBe(minimized)
    // Restored: the full window is measured again before it is fitted.
    elementSize(HTMLElement.prototype, FULL)
    await click('git-connect-restore')
    expect(w.emitted('update:minimized')).toEqual([[true], [false]])
    expect(q('git-connect-restore')).toBeNull()
    // 15 + 270 and 10 + 355 stay inside 375 x 300.
    expect([panel().style.left, panel().style.top, panel().style.width, panel().style.height]).toEqual(['10px', '15px', '355px', '270px'])
    // The footer sits in the shell body, which scrolls inside that on-screen box.
    const body = panel().querySelector('.ui-modeless-body')
    for (const sel of CONTROLS) {
      expect(body?.contains(q(sel)), sel).toBe(true)
      expect(q<HTMLInputElement>(sel)?.disabled, sel).toBe(false)
    }
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe(GIT_URL)
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe(TYPED)
  })

  it('restoring a window that still fits leaves it where it is', async () => {
    viewportSize(375, 667)
    await mountWindow()
    modelessButton('minimize')?.click()
    await settle()
    const before = panel()
    elementSize(HTMLElement.prototype, TITLEBAR)
    viewportSize(375, 600)
    window.dispatchEvent(new Event('resize'))
    elementSize(HTMLElement.prototype, FULL)
    await click('git-connect-restore')
    expect(panel()).toBe(before)
    expect(panel().style.height).toBe('360px')
  })

  it('a window that still fits is left where it is', async () => {
    viewportSize(1280, 800)
    await mountWindow()
    const before = panel()
    elementSize(before, { left: 750, top: 180, width: 500, height: 360 })
    viewportSize(1270, 790)
    window.dispatchEvent(new Event('resize'))
    await settle()
    expect(panel()).toBe(before)
    expect(panel().style.width).toBe('500px')
  })
})
