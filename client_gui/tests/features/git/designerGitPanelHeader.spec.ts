import checkMessages from '@/features/designer/inspector/features/checkSettings/messages'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { click, countOf, mountPanel, q, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

for (const [locale, messages] of Object.entries(checkMessages)) i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { checkSettings: messages } } })

describe('DesignerGitPanel header and nothing to do', () => {
  it('shows the work branch and Base with no card, and leaves the badge unset', async () => {
    const fake = createGitSourceFake()
    const w = await mountPanel(fake)
    expect(text('git-work-branch')).toBe('flowgate_v02_0008')
    expect(text('git-base-branch')).toBe('flow/0001 ← —')
    expect(q('git-exceptions')).toBeNull()
    expect(w.emitted('badge-change')).toBeUndefined()
  })

  it('reads an unknown Flow base as a dash and shows Git off when Git is disabled', async () => {
    await mountPanel(createGitSourceFake({ status: gitStatus({ baseBranch: null, enabled: false }) }))
    expect(text('git-base-branch')).toBe('flow/0001 ← —')
    expect(text('git-header-line')).toBe('Git 미사용')
  })

  it('refresh reads the status again', async () => {
    const fake = createGitSourceFake()
    await mountPanel(fake)
    const reads = countOf(fake, 'loadStatus')
    await click('git-refresh')
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })

  it('reads again when the tab comes into view, not while hidden', async () => {
    const fake = createGitSourceFake()
    const w = await mountPanel(fake, { active: false })
    const reads = countOf(fake, 'loadStatus')
    await w.setProps({ active: true })
    await settle()
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
  })
})
