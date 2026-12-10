import { describe, expect, it } from 'vitest'
import type { GitProvisionResult } from '@/features/git/types'
import { gitError } from '@testkit/seed/features/git/gitSourceFake'
import { PROJECT, callsOf, click, connected, countOf, mountPanel, offlineSource, openAndFill, q, text } from '@testkit/seed/features/git/gitPanelScreen'

const failedProvision: GitProvisionResult = { status: 'failed', mode: 'clone', busy: false, provision: null }

describe('saved but the Base not prepared', () => {
  it('a failed provision result leaves the window open, and retrying the preparation provisions again', async () => {
    const fake = offlineSource()
    fake.once('provisionGit', async () => failedProvision)
    await mountPanel(fake)
    await openAndFill()
    const reads = countOf(fake, 'loadStatus')
    await click('git-connect-submit')

    expect(q('git-connect-window')).not.toBeNull()
    expect(text('git-connect-message')).toBe('설정은 저장됐지만 저장소 준비에 실패했습니다. 저장소 준비를 다시 시도하세요.')
    expect(callsOf(fake, 'fetchGitProvision')).toContainEqual([PROJECT])
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
    // The tab follows the server: Git is on now, so the connected view, not the unlinked card.
    expect(connected()).toBe(true)
    expect(text('git-connect-retry-provision')).toBe('저장소 준비 다시 시도')

    await click('git-connect-retry-provision')
    expect(countOf(fake, 'provisionGit')).toBe(2)
    // Preparing again does not test or save again.
    expect(countOf(fake, 'testGitConnection')).toBe(1)
    expect(countOf(fake, 'saveGitConfig')).toBe(1)
    expect(q('git-connect-window')).toBeNull()
    expect(countOf(fake, 'loadStatus')).toBe(reads + 2)
  })

  it('a git_busy provision answer has its own words and is not done either', async () => {
    const fake = offlineSource({
      provisionGit: async (): Promise<GitProvisionResult> => ({ status: 'failed', mode: 'none', busy: true, provision: null }),
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-window')).not.toBeNull()
    expect(text('git-connect-message')).toBe(
      '설정은 저장됐지만 다른 Git 작업이 진행 중이라 저장소를 준비하지 못했습니다. 잠시 후 다시 시도하세요.',
    )
    expect(countOf(fake, 'fetchGitProvision')).toBeGreaterThan(0)
    await click('git-connect-retry-provision')
    expect(countOf(fake, 'provisionGit')).toBe(2)
    expect(q('git-connect-window')).not.toBeNull()
  })

  it.each([
    ['500', () => gitError(500, 'git_error'), '설정은 저장됐지만 저장소 준비에 실패했습니다. 저장소 준비를 다시 시도하세요.'],
    ['409 git_busy', () => gitError(409, 'git_busy'), '설정은 저장됐지만 다른 Git 작업이 진행 중이라 저장소를 준비하지 못했습니다. 잠시 후 다시 시도하세요.'],
    ['403', () => gitError(403, 'forbidden'), '설정은 저장됐지만 저장소를 준비할 권한이 없습니다.'],
  ])('a failed provision request (%s) is not done and keeps the window open', async (_label, error, words) => {
    const fake = offlineSource({ provisionGit: () => Promise.reject(error()) })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-window')).not.toBeNull()
    expect(text('git-connect-message')).toBe(words)
  })

  it('a provision state that says Git is off offers no preparation, since it would be refused', async () => {
    const fake = offlineSource({
      provisionGit: async () => failedProvision,
      fetchGitProvision: async () => ({ configured: false, enabled: false, baseCheckoutExists: false, lastAttemptResult: null }),
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-window')).not.toBeNull()
    expect(q('git-connect-retry-provision')).toBeNull()
  })

  it('an unreadable provision state still offers preparing again', async () => {
    const fake = offlineSource({
      provisionGit: async () => failedProvision,
      fetchGitProvision: () => Promise.reject(gitError(500, 'internal')),
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-retry-provision')).not.toBeNull()
  })
})
