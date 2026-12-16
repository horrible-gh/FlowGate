import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { GIT_PROJECT_ID, createGitSourceFake, gitStatus, pendingRow, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { mountPanel, q } from '@testkit/seed/features/git/gitPanelScreen'
import { grantProject, grantSystemAdmin, grantSystemNothing, resetCapabilities } from '@testkit/seed/shared/permissions/capabilities'

// The Git panel follows the server's `project.git.write` for its project: a "no" turns the write actions off (the base
// commit and revert); the merge and review actions are under `project.git.merge` (see gitMergeRefused), so a view-only
// role is refused both. "Allowed" or "no answer yet" leaves the panel as it was.

registerAppMessages(i18n)

beforeEach(() => {
  // Requests the panel makes on its own never answer, as in the old setup.
  apiFake.on('GET /api/v1/*', apiFake.hold().reply)
  i18n.global.locale.value = 'ko'
  resetCapabilities()
})

const WRITE_ACTIONS = ['git-dirty-commit', 'git-dirty-revert']
const MERGE_ACTIONS = ['git-review-approve', 'git-review-reject', 'git-review-abort']
const ACTIONS = [...MERGE_ACTIONS, ...WRITE_ACTIONS]

const button = (id: string): HTMLButtonElement => {
  const element = q<HTMLButtonElement>(id)
  if (!element) throw new Error(`missing ${id}`)
  return element
}

async function mountPanelWithCards(overrides: Record<string, unknown> = {}) {
  const git = createGitSourceFake({
    status: gitStatus({
      pending: [pendingRow({ reviewState: 'resolved_pending_review' })],
      baseDirty: { files: ['a.ts'], mergeInProgress: false, aiRun: false },
    }),
  })
  // This suite seeds the server's permission block itself; do not replace it with the default developer reply.
  const wrapper = await mountPanel(git, overrides, null)
  return { wrapper, git }
}

const countOf = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).length

describe('Git panel and project.git.write', () => {
  it('refused for a view-only role: every action is off', async () => {
    grantProject(GIT_PROJECT_ID, 'role_viewer', {
      'project.git.write': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.git.merge': { reason: 'role_limit', minimum_role: 'role_reviewer' },
    })
    await mountPanelWithCards()
    for (const id of ACTIONS) expect(button(id).disabled, id).toBe(true)
  })

  it('write refused alone (a reviewer): the write actions are off, the merge and review ones stay on', async () => {
    grantProject(GIT_PROJECT_ID, 'role_reviewer', { 'project.git.write': { reason: 'role_limit', minimum_role: 'role_developer' } })
    await mountPanelWithCards()
    for (const id of WRITE_ACTIONS) expect(button(id).disabled, id).toBe(true)
    for (const id of MERGE_ACTIONS) expect(button(id).disabled, id).toBe(false)
  })

  it('allowed: the actions are on as before', async () => {
    grantProject(GIT_PROJECT_ID, 'role_developer')
    await mountPanelWithCards()
    for (const id of ['git-review-approve', 'git-dirty-commit']) expect(button(id).disabled, id).toBe(false)
  })

  it('no answer yet: nothing is turned off, since the server still checks every Git call', async () => {
    await mountPanelWithCards()
    expect(button('git-dirty-commit').disabled).toBe(false)
  })

  it("another project's refusal does not turn this panel off", async () => {
    grantProject('some-other-project', 'role_viewer', { 'project.git.write': { reason: 'role_limit' } })
    await mountPanelWithCards()
    expect(button('git-dirty-commit').disabled).toBe(false)
  })
})

describe('the abort-failure list (administrators) follows the server\'s system.settings.manage', () => {
  async function mountWith(allowed: boolean | null, props: Record<string, unknown> = {}) {
    if (allowed === true) grantSystemAdmin()
    if (allowed === false) grantSystemNothing()
    const git = createGitSourceFake(
      { status: gitStatus({ pending: [pendingRow()] }) },
      { fetchAbortFailures: async () => [] },
    )
    const wrapper = await mountPanel(git, props)
    return { wrapper, git }
  }

  it('the person the server lets manage system settings reads the list', async () => {
    const { git } = await mountWith(true)
    expect(countOf(git, 'fetchAbortFailures')).toBeGreaterThan(0)
  })

  it('anyone else, or no answer yet, never makes the request', async () => {
    const denied = await mountWith(false)
    expect(countOf(denied.git, 'fetchAbortFailures')).toBe(0)
    denied.wrapper.unmount()
    resetCapabilities()
    const unanswered = await mountWith(null)
    expect(countOf(unanswered.git, 'fetchAbortFailures')).toBe(0)
  })

  it("an explicit isAdmin prop still wins over the capabilities (the panel's own override)", async () => {
    const { git } = await mountWith(false, { isAdmin: true })
    expect(countOf(git, 'fetchAbortFailures')).toBeGreaterThan(0)
  })
})
