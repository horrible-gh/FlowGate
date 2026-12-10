import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import type { GitConfigSave } from '@/features/git/types'
import { gitError } from '@testkit/seed/features/git/gitSourceFake'
import { consoleCapture, type ConsoleCapture } from '@testkit/browser/consoleCapture'
import { exposed } from '@testkit/mount/exposed'
import {
  GIT_URL,
  PROJECT,
  TOKEN,
  click,
  callsOf,
  countOf,
  mountPanel,
  offStatus,
  offlineSource,
  openAndFill,
  q,
  text,
} from '@testkit/seed/features/git/gitPanelScreen'
import { settle } from '@testkit/time/settle'

const STORED_REPO = 'https://gitlab.example.com/team/app.git'

/** The page, the panel's events and the captured logs never carry the typed token. */
function leakCheck(w: VueWrapper, logs?: ConsoleCapture) {
  expect(document.body.innerHTML).not.toContain(TOKEN)
  expect(JSON.stringify(w.emitted())).not.toContain(TOKEN)
  if (logs) expect(JSON.stringify(logs.entries)).not.toContain(TOKEN)
}

describe('existing settings with Git off', () => {
  it('fills the window with the stored settings, never the token; with no token typed the stored one is used', async () => {
    const fake = offlineSource({
      fetchGitConfig: async () => ({
        configured: true,
        repoUrl: STORED_REPO,
        provider: 'gitlab',
        username: 'ci',
        baseBranch: 'develop',
        enabled: false,
        hasSecret: true,
      }),
    })
    await mountPanel(fake)
    await click('git-unlinked-connect')
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe(STORED_REPO)
    expect(q<HTMLSelectElement>('git-connect-provider')?.value).toBe('gitlab')
    expect(q<HTMLInputElement>('git-connect-username')?.value).toBe('ci')
    expect(q<HTMLInputElement>('git-connect-branch')?.value).toBe('develop')
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-secret')?.placeholder).toBe('저장된 토큰 사용 · 바꿀 때만 입력')

    await click('git-connect-submit')
    // An empty token field goes up as null, so the stored token is kept.
    const sent: GitConfigSave = { repoUrl: STORED_REPO, provider: 'gitlab', username: 'ci', secret: null, baseBranch: 'develop' }
    expect(callsOf(fake, 'testGitConnection')).toContainEqual([PROJECT, sent])
    expect(callsOf(fake, 'saveGitConfig')).toContainEqual([PROJECT, sent])
    expect(q('git-connect-window')).toBeNull()
  })

  it('a provider the window does not list opens as Generic Git', async () => {
    const fake = offlineSource({
      fetchGitConfig: async () => ({
        configured: true,
        repoUrl: GIT_URL,
        provider: 'bitbucket',
        username: null,
        baseBranch: 'main',
        enabled: false,
        hasSecret: false,
      }),
    })
    await mountPanel(fake)
    await click('git-unlinked-connect')
    expect(q<HTMLSelectElement>('git-connect-provider')?.value).toBe('generic')
    expect(q<HTMLInputElement>('git-connect-username')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-secret')?.placeholder).toBe('')
  })

  it('an unreadable config leaves an empty form with a note, and the unlinked card stays', async () => {
    const fake = offlineSource({ fetchGitConfig: () => Promise.reject(gitError(500, 'internal')) })
    await mountPanel(fake)
    await click('git-unlinked-connect')
    expect(q('git-connect-window')).not.toBeNull()
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-branch')?.value).toBe('main')
    expect(text('git-connect-message')).toBe('기존 Git 설정을 불러오지 못했습니다. 값을 직접 입력하세요.')
    expect(q('git-unlinked')).not.toBeNull()
    expect(q('git-status-error')).toBeNull()
  })
})

describe('the token stays out of sight', () => {
  it('through a test, a failed connect whose server text carries the token, and a successful one', async () => {
    const logs = consoleCapture(['log', 'info', 'warn', 'error', 'debug'])
    const fake = offlineSource()
    // The server's message repeats the URL with the token; it is never shown.
    const leaky = Object.assign(new Error(`fatal: https://${TOKEN}@github.com/org/repo.git`), {
      isAxiosError: true,
      response: { status: 500, data: { ok: false, error: { code: 'git_error', message: `https://${TOKEN}@github.com` } } },
    })
    fake.once('saveGitConfig', () => Promise.reject(leaky))
    const w = await mountPanel(fake)
    await openAndFill()
    expect(q<HTMLInputElement>('git-connect-secret')?.getAttribute('value')).toBeNull()

    await click('git-connect-test')
    leakCheck(w, logs)
    await click('git-connect-submit')
    expect(text('git-connect-message')).toBe('Git 설정을 저장하지 못했습니다.')
    leakCheck(w, logs)

    await click('git-connect-submit')
    expect(q('git-connect-window')).toBeNull()
    leakCheck(w, logs)
    // The only place it went: the request bodies.
    expect(callsOf(fake, 'saveGitConfig').at(-1)).toEqual([PROJECT, expect.objectContaining({ secret: TOKEN })])

    // Opening again starts without it.
    fake.db.status = offStatus()
    await exposed<{ refresh: () => Promise<void> }>(w).refresh()
    await settle()
    await click('git-unlinked-connect')
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
  })

  it('a provision failure keeps no token in view', async () => {
    const fake = offlineSource({ provisionGit: async () => ({ status: 'failed', mode: 'clone', busy: false, provision: null }) })
    const w = await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-window')).not.toBeNull()
    leakCheck(w)
    expect(countOf(fake, 'provisionGit')).toBe(1)
  })
})
