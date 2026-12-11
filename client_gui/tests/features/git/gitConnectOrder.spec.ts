import { describe, expect, it } from 'vitest'
import type { GitConfigSave, GitConnectionTest, GitProvisionResult } from '@/features/git/types'
import { gitError, gitNetworkError } from '@testkit/seed/features/git/gitSourceFake'
import {
  GIT_URL,
  PROJECT,
  TOKEN,
  click,
  connected,
  countOf,
  callsOf,
  methodOrder,
  mountPanel,
  offlineSource,
  openAndFill,
  q,
  text,
  typeInto,
  type GitFake,
} from '@testkit/seed/features/git/gitPanelScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const ok: GitConnectionTest = { reachable: true, authenticated: true, failureCode: null, remoteDefaultBranch: 'main' }

describe('the connect order', () => {
  it('test, then save with Git on, then provision, then refresh: the window closes and the connected view is back', async () => {
    const fake = offlineSource()
    const w = await mountPanel(fake)
    expect(countOf(fake, 'fetchGitConfig')).toBe(0)
    await openAndFill()
    expect(callsOf(fake, 'fetchGitConfig')).toContainEqual([PROJECT])
    const reads = countOf(fake, 'loadStatus')
    await click('git-connect-submit')

    const sent: GitConfigSave = { repoUrl: GIT_URL, provider: 'github', username: 'dev', secret: TOKEN, baseBranch: 'v0.2' }
    expect(callsOf(fake, 'testGitConnection')).toContainEqual([PROJECT, sent])
    expect(callsOf(fake, 'saveGitConfig')).toContainEqual([PROJECT, sent])
    expect(callsOf(fake, 'provisionGit')).toContainEqual([PROJECT])
    const order = methodOrder(fake)
    expect(order.indexOf('testGitConnection')).toBeLessThan(order.indexOf('saveGitConfig'))
    expect(order.indexOf('saveGitConfig')).toBeLessThan(order.indexOf('provisionGit'))
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
    expect(order.lastIndexOf('loadStatus')).toBeGreaterThan(order.indexOf('provisionGit'))

    expect(q('git-connect-window')).toBeNull()
    expect(connected()).toBe(true)
    expect(countOf(fake, 'fetchGitProvision')).toBe(0)
    // The window is the panel's own: the window list never carried it.
    expect(((w.emitted('windows-change') ?? []) as unknown[][][]).every(([list]) => list.length === 0)).toBe(true)
  })

  it('a mode none provision (the Base is already there) is done as well', async () => {
    const fake = offlineSource({
      provisionGit: async (): Promise<GitProvisionResult> => ({ status: 'ok', mode: 'none', busy: false, provision: null }),
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(q('git-connect-window')).toBeNull()
    expect(connected()).toBe(true)
  })

  it('runs one request at a time', async () => {
    const pending = deferred<GitConnectionTest>()
    const fake: GitFake = offlineSource({ testGitConnection: () => pending.promise })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(text('git-connect-submit')).toBe('연결 중…')
    expect(q<HTMLButtonElement>('git-connect-submit')?.disabled).toBe(true)
    expect(q<HTMLButtonElement>('git-connect-test')?.disabled).toBe(true)
    // The buttons are off while the test runs: pressing them starts nothing.
    await click('git-connect-submit')
    await click('git-connect-test')
    expect(countOf(fake, 'testGitConnection')).toBe(1)
    pending.resolve(ok)
    await settle()
    expect(countOf(fake, 'saveGitConfig')).toBe(1)
  })
})

describe('the connection test stops before anything is saved', () => {
  it('the test button runs the test only and shows its outcome beside it; typing clears the outcome', async () => {
    const fake = offlineSource()
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-test')
    expect(countOf(fake, 'testGitConnection')).toBe(1)
    expect(text('git-connect-test-status')).toBe('연결 가능')
    expect(countOf(fake, 'saveGitConfig')).toBe(0)
    expect(countOf(fake, 'provisionGit')).toBe(0)
    await typeInto('git-connect-branch', 'main')
    expect(text('git-connect-test-status')).toBe('')
  })

  it.each([
    ['unreachable', { reachable: false, authenticated: null, failureCode: 'unreachable' }, '원격 저장소에 접근하지 못했습니다. 저장소 URL을 확인하세요.'],
    ['auth failed', { reachable: true, authenticated: false, failureCode: 'auth_failed' }, '인증에 실패했습니다. 사용자명과 인증 토큰을 확인하세요.'],
    ['other git failure', { reachable: true, authenticated: null, failureCode: 'git_error' }, '연결 테스트에 실패했습니다.'],
  ])('a test answer of %s saves nothing and shows the cause in the window', async (_label, answer, words) => {
    const fake = offlineSource({
      testGitConnection: async () => ({ remoteDefaultBranch: null, ...answer }) as GitConnectionTest,
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-test')
    expect(text('git-connect-test-status')).toBe(words)
    await click('git-connect-submit')
    expect(countOf(fake, 'saveGitConfig')).toBe(0)
    expect(countOf(fake, 'provisionGit')).toBe(0)
    expect(text('git-connect-message')).toBe(words)
    expect(q('git-connect-window')).not.toBeNull()
    expect(q('git-unlinked')).not.toBeNull()
    expect(q<HTMLButtonElement>('git-connect-submit')?.disabled).toBe(false)
  })

  it.each([
    ['403', () => gitError(403, 'forbidden'), '이 프로젝트의 Git 설정을 바꿀 권한이 없습니다.'],
    ['422', () => gitError(422, 'invalid_request'), '입력값을 서버가 받아들이지 않았습니다. 입력값을 확인하세요.'],
    ['network', () => gitNetworkError(), '서버와 통신하지 못했습니다.'],
    ['500', () => gitError(500, 'git_unavailable'), '연결 테스트에 실패했습니다.'],
  ])('a refused test request (%s) has its own words and saves nothing', async (_label, error, words) => {
    const fake = offlineSource({ testGitConnection: () => Promise.reject(error()) })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(text('git-connect-message')).toBe(words)
    expect(countOf(fake, 'saveGitConfig')).toBe(0)
  })
})

describe('a failed save', () => {
  it.each([
    ['500', () => gitError(500, 'internal'), 'Git 설정을 저장하지 못했습니다.'],
    ['403', () => gitError(403, 'forbidden'), '이 프로젝트의 Git 설정을 바꿀 권한이 없습니다.'],
    ['422', () => gitError(422, 'invalid_request'), '입력값을 서버가 받아들이지 않았습니다. 입력값을 확인하세요.'],
  ])('a save answer of %s runs no provision and keeps the window with the save failure', async (_label, error, words) => {
    const fake = offlineSource({ saveGitConfig: () => Promise.reject(error()) })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(countOf(fake, 'provisionGit')).toBe(0)
    expect(text('git-connect-message')).toBe(words)
    expect(q('git-connect-window')).not.toBeNull()
    expect(q('git-connect-retry-provision')).toBeNull()
    expect(q('git-unlinked')).not.toBeNull()
  })
})
