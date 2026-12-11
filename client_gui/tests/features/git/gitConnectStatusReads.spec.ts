import { describe, expect, it } from 'vitest'
import { createGitSourceFake, gitError, gitNetworkError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { click, connected, countOf, failedRead, mountPanel, offStatus, offlineSource, openAndFill, q } from '@testkit/seed/features/git/gitPanelScreen'
import { settle } from '@testkit/time/settle'

describe('status decision of the Git tab', () => {
  it.each([
    ['a failed read (500)', () => Promise.reject(gitError(500, 'internal')), 'git-status-error'],
    ['a refused read (403)', () => Promise.reject(gitError(403, 'forbidden')), 'git-status-error'],
    ['a missing project (404)', () => Promise.reject(gitError(404, 'not_found')), 'git-status-error'],
    ['no answer (network)', () => Promise.reject(gitNetworkError()), 'git-status-error'],
    ['enabled: false', () => Promise.resolve(offStatus()), 'git-unlinked'],
    ['enabled: true (a Flow with work pending)', () => Promise.resolve(gitStatus({ pending: [pendingRow()] })), 'git-exceptions'],
  ])('a status answer of %s shows %s only', async (_label, answer, shown) => {
    const fake = createGitSourceFake({}, { loadStatus: answer })
    await mountPanel(fake)
    for (const sel of ['git-status-error', 'git-unlinked', 'git-exceptions']) {
      expect(q(sel) !== null, sel).toBe(sel === shown)
    }
  })
})

describe('a re-read that fails over the unlinked card', () => {
  it('a failed re-read on coming back to the tab shows the read-failure card, and retry reads again', async () => {
    const fake = offlineSource()
    const w = await mountPanel(fake, { active: true })
    expect(q('git-unlinked')).not.toBeNull()

    fake.once('loadStatus', () => Promise.reject(gitNetworkError()))
    await w.setProps({ active: false })
    await w.setProps({ active: true })
    await settle()
    expect(failedRead()).toBe(true)

    // A retry that fails again stays on the card; one that answers shows the answer.
    fake.once('loadStatus', () => Promise.reject(gitNetworkError()))
    await click('git-status-retry')
    expect(failedRead()).toBe(true)
    await click('git-status-retry')
    expect(q('git-status-error')).toBeNull()
    expect(q('git-unlinked')).not.toBeNull()
  })

  it('a connect that saved and prepared, then no answer to the status read, is not unlinked; retry shows the connected view', async () => {
    const fake = offlineSource()
    await mountPanel(fake)
    await openAndFill()
    fake.once('loadStatus', () => Promise.reject(gitNetworkError()))
    await click('git-connect-submit')
    expect(countOf(fake, 'saveGitConfig')).toBe(1)
    expect(countOf(fake, 'provisionGit')).toBe(1)
    expect(q('git-connect-window')).toBeNull()
    expect(failedRead()).toBe(true)

    await click('git-status-retry')
    expect(connected()).toBe(true)
  })

  it('a connected project keeps its last answer when a re-read fails', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const w = await mountPanel(fake, { active: true })
    expect(q('git-exceptions')).not.toBeNull()
    fake.once('loadStatus', () => Promise.reject(gitNetworkError()))
    await w.setProps({ active: false })
    await w.setProps({ active: true })
    await settle()
    expect(q('git-status-error')).toBeNull()
    expect(q('git-unlinked')).toBeNull()
    expect(q('git-exceptions')).not.toBeNull()
  })
})
