import { describe, expect, it } from 'vitest'
import { click, confirmDialog, countOf, mountPanel, modelessButton, q, text } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitError, gitNetworkError, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'
import { exposed } from '@testkit/mount/exposed'

// The Git tab with Git off (unlinked), with a failed status read and with Git on:
// exactly one of them shows. `Connect Git` opens the connect modeless next to the panel's own windows.

const off = () =>
  gitStatus({
    enabled: false,
    baseBranch: null,
    pending: [pendingRow()],
    baseDirty: { files: ['src/a.ts'], mergeInProgress: false, aiRun: false },
  })

describe('DesignerGitPanel unlinked, failed read and connected states are exclusive', () => {
  it('Git off shows the unlinked card only, with no exception card', async () => {
    await mountPanel(createGitSourceFake({ status: off() }))
    expect(q('git-unlinked')).not.toBeNull()
    expect(text('git-unlinked-heading')).toBe('Git 미연동')
    expect(text('git-unlinked-connect')).toBe('Git 연결')
    expect(q('git-unlinked')?.querySelector('svg')).not.toBeNull()
    expect(q('git-exceptions')).toBeNull()
    expect(q('git-status-error')).toBeNull()
  })

  it('a failed read shows its own card, never the unlinked card', async () => {
    const fake = createGitSourceFake({}, { loadStatus: async () => { throw gitError(500, 'internal') } })
    await mountPanel(fake)
    expect(q('git-status-error')).not.toBeNull()
    expect(text('git-status-error-reason')).toBe('Git 상태를 읽을 수 없습니다.')
    expect(q('git-unlinked')).toBeNull()
    expect(q('git-exceptions')).toBeNull()
  })

  it('a network failure keeps its own words', async () => {
    const fake = createGitSourceFake({}, { loadStatus: async () => { throw gitNetworkError() } })
    await mountPanel(fake)
    expect(text('git-status-error-reason')).toBe('서버와 통신하지 못했습니다.')
    expect(q('git-unlinked')).toBeNull()
  })

  it('Git on shows neither card and keeps the exception list', async () => {
    await mountPanel(createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) }))
    expect(q('git-unlinked')).toBeNull()
    expect(q('git-status-error')).toBeNull()
    expect(q('git-exceptions')).not.toBeNull()
  })

  it('retry reads again and shows what the server now says', async () => {
    const fake = createGitSourceFake({ status: off() })
    fake.once('loadStatus', async () => {
      throw gitError(500, 'internal')
    })
    await mountPanel(fake)
    expect(q('git-status-error')).not.toBeNull()
    await click('git-status-retry')
    expect(q('git-status-error')).toBeNull()
    expect(q('git-unlinked')).not.toBeNull()
  })

  it('switches when a refresh finds Git on', async () => {
    const fake = createGitSourceFake({ status: off() })
    await mountPanel(fake)
    expect(q('git-unlinked')).not.toBeNull()
    fake.db.status = gitStatus()
    await click('git-refresh')
    expect(q('git-unlinked')).toBeNull()
  })

  it('a failed re-read after a remote apply failure shows only the read-failure card; a good read brings the failure card and the retry button back', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    fake.once('finalize', async () => {
      throw gitError(500, 'push_rejected')
    })
    await mountPanel(fake)
    await click('git-hold-apply')
    await confirmDialog()
    expect(q('git-push-card')).not.toBeNull()

    fake.once('loadStatus', async () => {
      throw gitError(500, 'internal')
    })
    await click('git-refresh')
    expect(q('git-status-error')).not.toBeNull()
    expect(q('git-exceptions')).toBeNull()
    expect(q('git-push-card')).toBeNull()
    expect(q('git-push-retry')).toBeNull()
    expect(q('git-unlinked')).toBeNull()

    await click('git-status-retry')
    expect(q('git-status-error')).toBeNull()
    expect(q('git-push-card')).not.toBeNull()
    await click('git-push-retry')
    expect(countOf(fake, 'finalize')).toBe(2)
    expect(fake.calls.filter((call) => call.method === 'finalize').at(-1)?.args).toEqual(['p.m.0001', 'merge', 'main'])
  })

  it('Git off hides the header, which stays in the page; Git on shows it again', async () => {
    const fake = createGitSourceFake({ status: off() })
    const w = await mountPanel(fake)
    expect(q('git-head')?.style.display).toBe('none')
    expect(text('git-base-branch')).toBe('flow/0001 ← —')
    fake.db.status = gitStatus()
    await exposed<{ refresh(): Promise<void> }>(w).refresh()
    await settle()
    expect(q('git-unlinked')).toBeNull()
    expect(q('git-head')?.style.display).toBe('')
  })

  it('a failed read keeps the header and its refresh on screen', async () => {
    const fake = createGitSourceFake({}, { loadStatus: async () => { throw gitError(500, 'internal') } })
    await mountPanel(fake)
    expect(q('git-head')?.style.display).toBe('')
    expect(q('git-refresh')).not.toBeNull()
  })
})

describe('DesignerGitPanel Git connect modeless window', () => {
  it('the Git connect button opens the window and the close button closes it', async () => {
    const w = await mountPanel(createGitSourceFake({ status: off() }))
    expect(q('git-connect-window')).toBeNull()
    await click('git-unlinked-connect')
    expect(q('git-connect-window')).not.toBeNull()
    expect(text('git-connect-title')).toBe('⑂ Git 연결')
    modelessButton('close')?.click()
    await settle()
    expect(q('git-connect-window')).toBeNull()
    // The connect window is not in the panel's own window list.
    const reported = (w.emitted('windows-change') ?? []) as unknown[][][]
    expect(reported.every(([list]) => list.length === 0)).toBe(true)
  })

  it('minimize and restore keep the window open', async () => {
    await mountPanel(createGitSourceFake({ status: off() }))
    await click('git-unlinked-connect')
    modelessButton('minimize')?.click()
    await settle()
    expect(text('git-connect-restore')).toBe('⑂ Git 연결 창 복원')
    await click('git-connect-restore')
    expect(q('git-connect-restore')).toBeNull()
    expect(q('git-connect-window')).not.toBeNull()
  })

  it('the cancel button closes the window', async () => {
    await mountPanel(createGitSourceFake({ status: off() }))
    await click('git-unlinked-connect')
    await click('git-connect-cancel')
    expect(q('git-connect-window')).toBeNull()
  })

  it('another project closes the window', async () => {
    const w = await mountPanel(createGitSourceFake({ status: off() }))
    await click('git-unlinked-connect')
    await w.setProps({ projectId: 'p2' })
    await settle()
    expect(q('git-connect-window')).toBeNull()
  })

  // The requests themselves are covered by the connect flow specs: test and connect go to the
  // Git settings contracts only and show nothing before the server answers.
  it('test and connect use the Git settings contracts only, never a panel action', async () => {
    const fake = createGitSourceFake({ status: off() }, { testGitConnection: () => new Promise<never>(() => undefined) })
    await mountPanel(fake)
    await click('git-unlinked-connect')
    const remote = q('git-connect-remote') as HTMLInputElement
    remote.value = 'https://github.com/org/repo.git'
    remote.dispatchEvent(new Event('input'))
    await settle()
    await click('git-connect-test')
    expect(text('git-connect-test-status')).toBe('')
    expect(text('git-connect-message')).toBe('')
    expect(q('git-connect-window')).not.toBeNull()
    expect(q('git-unlinked')).not.toBeNull()
    expect(countOf(fake, 'testGitConnection')).toBe(1)
    expect(countOf(fake, 'saveGitConfig')).toBe(0)
    for (const call of ['finalize', 'push', 'baseCommit', 'baseRevert', 'baseRemove']) {
      expect(countOf(fake, call), call).toBe(0)
    }
  })

  it('readOnly turns the Git connect button off', async () => {
    await mountPanel(createGitSourceFake({ status: off() }), { readOnly: true })
    const button = q('git-unlinked-connect') as HTMLButtonElement
    expect(button.disabled).toBe(true)
    button.click()
    await settle()
    expect(q('git-connect-window')).toBeNull()
  })
})
