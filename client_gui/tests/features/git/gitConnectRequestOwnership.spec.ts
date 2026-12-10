import { describe, expect, it } from 'vitest'
import type { GitSource } from '@/features/git'
import type { GitConfigSave, GitConfigView, GitConnectionTest, GitProvisionResult } from '@/features/git/types'
import {
  GIT_URL,
  PROJECT,
  callsOf,
  click,
  connected,
  countOf,
  methodOrder,
  modelessButton,
  mountPanel,
  offlineSource,
  openAndFill,
  q,
  serveSave,
  text,
  typeInto,
  type GitFake,
} from '@testkit/seed/features/git/gitPanelScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const URL_B = 'https://github.com/org/other.git'
const ok: GitConnectionTest = { reachable: true, authenticated: true, failureCode: null, remoteDefaultBranch: 'main' }

/**
 * A server whose saves (or provisions, by `hold`) wait at a gate: `held` counts the waiting requests and `release` lets
 * them go on. `seen` records the saved and the prepared repository and the most settings changes running at once.
 */
function gatedServer(hold: 'save' | 'provision') {
  const seen = { saved: null as string | null, prepared: null as string | null, running: 0, most: 0 }
  const gates: Array<() => void> = []
  const holder: { fake?: GitFake } = {}
  async function change<T>(kind: 'save' | 'provision', apply: () => T): Promise<T> {
    seen.running += 1
    seen.most = Math.max(seen.most, seen.running)
    try {
      if (kind === hold) await new Promise<void>((resolve) => gates.push(resolve))
      return apply()
    } finally {
      seen.running -= 1
    }
  }
  const overrides: Partial<GitSource> = {
    saveGitConfig: (_projectId: string, input: GitConfigSave) =>
      change('save', (): GitConfigView => {
        seen.saved = input.repoUrl
        return serveSave(holder.fake!, input)
      }),
    provisionGit: () =>
      change('provision', (): GitProvisionResult => {
        seen.prepared = seen.saved
        return { status: 'ok', mode: 'clone', busy: false, provision: null }
      }),
  }
  const release = async () => {
    while (gates.length) {
      gates.shift()!()
      await settle()
    }
  }
  return { overrides, holder, seen, release, held: () => gates.length }
}

describe('one change request per project', () => {
  it.each(['save', 'provision'] as const)(
    'clicking the connect button again while the %s runs brings the same window back and sends nothing new',
    async (hold) => {
      const srv = gatedServer(hold)
      const fake = offlineSource(srv.overrides)
      srv.holder.fake = fake
      await mountPanel(fake)
      await openAndFill()
      await click('git-connect-submit')
      expect(srv.held()).toBe(1)
      modelessButton('minimize')?.click()
      await settle()

      await click('git-unlinked-connect')
      expect(q('git-connect-restore')).toBeNull()
      expect(countOf(fake, 'fetchGitConfig')).toBe(1)
      expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe(GIT_URL)
      expect(text('git-connect-submit')).toBe('연결 중…')
      expect(q<HTMLButtonElement>('git-connect-submit')?.disabled).toBe(true)
      // The buttons are off while the request runs: pressing them sends nothing.
      await click('git-connect-submit')
      await click('git-connect-test')
      expect(countOf(fake, 'testGitConnection')).toBe(1)

      await srv.release()
      expect(countOf(fake, 'saveGitConfig')).toBe(1)
      expect(countOf(fake, 'provisionGit')).toBe(1)
      expect(srv.seen).toMatchObject({ saved: GIT_URL, prepared: GIT_URL, most: 1 })
      expect(q('git-connect-window')).toBeNull()
      expect(connected()).toBe(true)
    },
  )

  it.each(['save', 'provision'] as const)(
    'closing and reopening while the %s runs makes the new window wait for it, then its own connect runs alone',
    async (hold) => {
      const srv = gatedServer(hold)
      const fake = offlineSource(srv.overrides)
      srv.holder.fake = fake
      await mountPanel(fake)
      await openAndFill()
      await click('git-connect-submit')
      expect(srv.held()).toBe(1)
      modelessButton('close')?.click()
      await settle()
      expect(q('git-connect-window')).toBeNull()

      // Reopened: the earlier request still runs, so the window shows it and sends nothing.
      await click('git-unlinked-connect')
      expect(q('git-connect-window')).not.toBeNull()
      expect(q<HTMLButtonElement>('git-connect-submit')?.disabled).toBe(true)
      expect(countOf(fake, 'fetchGitConfig')).toBe(1)
      await click('git-connect-submit')
      expect(countOf(fake, 'testGitConnection')).toBe(1)
      expect(countOf(fake, 'saveGitConfig') + countOf(fake, 'provisionGit')).toBe(hold === 'save' ? 1 : 2)

      // The earlier request runs its course.
      await srv.release()
      expect(countOf(fake, 'fetchGitConfig')).toBe(2)
      expect(q('git-connect-window')).not.toBeNull()
      expect(q<HTMLButtonElement>('git-connect-submit')?.disabled).toBe(false)

      await typeInto('git-connect-remote', URL_B)
      await typeInto('git-connect-branch', 'v0.2')
      await click('git-connect-submit')
      await srv.release()
      expect(countOf(fake, 'saveGitConfig')).toBe(2)
      expect(callsOf(fake, 'saveGitConfig').at(-1)).toEqual([PROJECT, expect.objectContaining({ repoUrl: URL_B })])
      expect(srv.seen).toMatchObject({ saved: URL_B, prepared: URL_B, most: 1 })
      const order = methodOrder(fake)
      expect(order.lastIndexOf('provisionGit')).toBeGreaterThan(order.lastIndexOf('saveGitConfig'))
      expect(q('git-connect-window')).toBeNull()
      expect(connected()).toBe(true)
    },
  )
})

describe('project switch and closing while a request runs', () => {
  it('another project closes the window, drops the late answer and reads the new project', async () => {
    const pending = deferred<GitConnectionTest>()
    const fake = offlineSource({ testGitConnection: () => pending.promise })
    const w = await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    expect(countOf(fake, 'testGitConnection')).toBe(1)

    await w.setProps({ projectId: 'p2' })
    await settle()
    expect(q('git-connect-window')).toBeNull()
    expect(callsOf(fake, 'loadStatus').at(-1)).toEqual(['p2'])
    expect(q('git-unlinked')).not.toBeNull()

    pending.resolve(ok)
    await settle()
    expect(countOf(fake, 'saveGitConfig')).toBe(0)
    expect(countOf(fake, 'provisionGit')).toBe(0)
    expect(q('git-connect-window')).toBeNull()

    // Opening again starts clean for the new project.
    await click('git-unlinked-connect')
    expect(callsOf(fake, 'fetchGitConfig').at(-1)).toEqual(['p2'])
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-secret')?.value).toBe('')
    expect(text('git-connect-message')).toBe('')
  })

  it('a late config answer of the old project does not fill the new window', async () => {
    const pending = deferred<GitConfigView>()
    const fake = offlineSource()
    fake.once('fetchGitConfig', () => pending.promise)
    const w = await mountPanel(fake)
    await click('git-unlinked-connect')
    await w.setProps({ projectId: 'p2' })
    await settle()
    await click('git-unlinked-connect')
    pending.resolve({
      configured: true,
      repoUrl: 'https://old.example.com/a.git',
      provider: 'gitea',
      username: 'old',
      baseBranch: 'old',
      enabled: false,
      hasSecret: true,
    })
    await settle()
    expect(q<HTMLInputElement>('git-connect-remote')?.value).toBe('')
    expect(q<HTMLInputElement>('git-connect-secret')?.placeholder).toBe('')
  })

  it('closing with × while saving drops the window, the late answer changes nothing in it, and the tab reads the server again', async () => {
    const saving = deferred<void>()
    const fake: GitFake = offlineSource({
      saveGitConfig: async (_projectId: string, input: GitConfigSave) => {
        await saving.promise
        return serveSave(fake, input)
      },
    })
    await mountPanel(fake)
    await openAndFill()
    await click('git-connect-submit')
    modelessButton('close')?.click()
    await settle()
    expect(q('git-connect-window')).toBeNull()
    const reads = countOf(fake, 'loadStatus')

    saving.resolve()
    await settle()
    expect(countOf(fake, 'provisionGit')).toBe(0)
    expect(q('git-connect-window')).toBeNull()
    expect(countOf(fake, 'loadStatus')).toBe(reads + 1)
    expect(q('git-unlinked')).toBeNull()
  })
})
