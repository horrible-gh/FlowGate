import { beforeEach, describe, expect, it } from 'vitest'
import PermissionNote from '@/components/ui/PermissionNote.vue'
import { parseCapabilities } from '@shared/permissions/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { grantProject, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

const ACTIONS = ['project.document.update', 'project.run', 'project.document.approve', 'project.git.write', 'project.git.merge']
const PROJECT_CAPABILITIES = 'GET /api/v1/projects/:id/capabilities'

async function note(projectId: string | null, extra: { locale?: 'ko' | 'en' | 'ja'; block?: ReturnType<typeof parseCapabilities> } = {}) {
  const { locale, ...props } = extra
  const { wrapper } = await mountApp(PermissionNote, { props: { projectId, actions: ACTIONS, ...props }, locale })
  return wrapper
}
const linesOf = (wrapper: Awaited<ReturnType<typeof note>>) => wrapper.findAll('[data-test="permission-note-line"]').map((l) => l.text())

beforeEach(() => { resetCapabilities() })

describe('PermissionNote: why the buttons are off, one line per reason', () => {
  it('gives one line naming the role and the role needed to a view-only person refused edit, run and Git for one reason', async () => {
    grantProject('p1', 'role_viewer', {
      'project.document.update': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.run': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.document.approve': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.git.write': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.git.merge': { reason: 'role_limit', minimum_role: 'role_developer' },
    })
    const wrapper = await note('p1')

    expect(linesOf(wrapper)).toHaveLength(1)
    expect(linesOf(wrapper)[0]).toContain('보기 전용')
    expect(linesOf(wrapper)[0]).toContain('개발자 이상 필요')
    expect(wrapper.get('[data-test="permission-note"]').attributes('role')).toBe('note')
  })

  it('explains only edit and run for a reviewer whose approve is on, in one line because the roles needed agree', async () => {
    grantProject('p1', 'role_reviewer', {
      'project.document.update': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.run': { reason: 'role_limit', minimum_role: 'role_developer' },
      'project.git.write': { reason: 'role_limit', minimum_role: 'role_developer' },
    })
    const wrapper = await note('p1')

    expect(linesOf(wrapper)).toHaveLength(1)
    expect(linesOf(wrapper)[0]).toContain('리뷰어')
  })

  it('gives different reasons different lines when run needs a higher role and edit is locked by a context rule', async () => {
    grantProject('p1', 'role_developer', {
      'project.run': { reason: 'role_limit', minimum_role: 'role_admin' },
      'project.document.update': { reason: 'context_rule', rule: 'document_editable' },
    })

    expect(linesOf(await note('p1'))).toHaveLength(2)
  })

  it('shows nothing for an administrator, with no project, or while no answer is in', async () => {
    grantProject('p1', 'role_admin')
    apiFake.on(PROJECT_CAPABILITIES, apiFake.hold().reply)

    expect((await note('p1')).find('[data-test="permission-note"]').exists()).toBe(false)
    expect((await note(null)).find('[data-test="permission-note"]').exists()).toBe(false)
    const unanswered = await note('p-unknown')
    await settle()
    // The question went out and nothing came back, which is the "no answer yet" this case stands for.
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects/p-unknown/capabilities'])
    expect(unanswered.find('[data-test="permission-note"]').exists()).toBe(false)
  })

  it.each([['en', 'View only'], ['ja', '閲覧のみ']] as const)('speaks %s', async (locale, roleWord) => {
    grantProject('p1', 'role_viewer', { 'project.run': { reason: 'role_limit', minimum_role: 'role_developer' } })
    const [line] = linesOf(await note('p1', { locale }))

    expect(line).toContain(roleWord)
    expect(line).not.toContain('gui.permissions')
  })
})

describe('PermissionNote with the answer that came with one document', () => {
  it("uses the document's block, context rules included, instead of the project's", async () => {
    grantProject('p1', 'role_developer') // the project says yes ...
    const block = parseCapabilities(wireBlock(['project.document.update'], 'role_developer', {
      'project.document.update': { reason: 'context_rule', rule: 'document_editable' },
    }))
    const { wrapper } = await mountApp(PermissionNote, { props: { projectId: 'p1', actions: ['project.document.update'], block } })

    // ... the document says no
    expect(wrapper.findAll('[data-test="permission-note-line"]').map((l) => l.text())).toEqual([expect.stringContaining('고칠 수 없는')])
  })
})
