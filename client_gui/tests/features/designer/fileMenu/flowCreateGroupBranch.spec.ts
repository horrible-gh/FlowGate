/** The New Flow dialog's base branch follows the chosen Group's stored branch. */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake } from '@testkit/network/apiFake'
import {
  OPTIONS_ROUTE, TREE_ROUTE, account, branchOptions, click, createRequests, disabled, el, input, openDialog, serveFlowCreate,
} from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

const tree = (branch = 'feature') => ({ data: { nodes: [
  { id: 'project:p', parent_id: null, node_type: 'project', label: 'p' },
  { id: 'module:p:m', parent_id: 'project:p', node_type: 'module', label: 'm', work_base_ref: branch },
  { id: 'module:p:plain', parent_id: 'project:p', node_type: 'module', label: 'plain', work_base_ref: null },
] } })
const options = () => branchOptions(['main', 'feature', 'other'])
const value = () => el<HTMLButtonElement>('base').value
const tag = () => el('base-tag')?.textContent ?? null

beforeEach(() => {
  serveFlowCreate()
  apiFake.on(TREE_ROUTE, apiFake.ok(tree()))
  apiFake.on(OPTIONS_ROUTE, apiFake.ok(options()))
})
afterEach(() => {
  setCurrentUser(null)
})

describe('New Flow: the base branch of the Group', () => {
  it('fills the Group branch, then the project base for a Group without one, and follows the Group', async () => {
    await openDialog()
    await settle()
    expect([value(), tag()]).toEqual(['feature', '그룹 기본'])
    await input('group', 'module:p:plain')
    expect([value(), tag()]).toEqual(['main', '프로젝트 기본'])
    await input('base', 'other')
    expect([value(), tag()]).toEqual(['other', null])
    await input('group', 'module:p:m')
    expect(value()).toBe('feature')
    el('base').click()
    await settle()
    expect([...el('base-list').children].map((item) => item.textContent?.trim()))
      .toEqual(['main프로젝트 기본', 'feature그룹 기본', 'other'])
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ module: 'm', work_base_ref: 'feature' })])
  })

  it.each(['groups', 'branches'])('ends the same when the %s answer first', async (first) => {
    const groups = apiFake.hold()
    const branches = apiFake.hold()
    apiFake.on(TREE_ROUTE, groups.reply)
    apiFake.on(OPTIONS_ROUTE, branches.reply)
    await openDialog()
    const answers = [() => groups.release(apiFake.ok(tree())), () => branches.release(apiFake.ok(options()))]
    for (const answer of first === 'groups' ? answers : [...answers].reverse()) {
      answer()
      await settle(3)
    }
    expect([value(), tag()]).toEqual(['feature', '그룹 기본'])
  })

  it('keeps a branch chosen before the Groups arrive, and through a second branch read', async () => {
    const groups = apiFake.hold()
    apiFake.on(TREE_ROUTE, groups.reply)
    await openDialog()
    await settle()
    await input('base', 'other')
    groups.release(apiFake.ok(tree()))
    await settle(3)
    expect(value()).toBe('other')
    apiFake.on(TREE_ROUTE, apiFake.ok(tree()))
    account()
    await settle(3)
    expect(value()).toBe('other')
  })

  it('leaves the field empty when the Group branch is not in the list', async () => {
    apiFake.on(TREE_ROUTE, apiFake.ok(tree('deleted')))
    await openDialog()
    await settle()
    await input('title', 'Flow')
    expect(value()).toBe('')
    expect(disabled()).toBe(true)
    await input('base', 'main')
    expect(disabled()).toBe(false)
  })

  it('marks a branch that is both only as the Group default', async () => {
    apiFake.on(TREE_ROUTE, apiFake.ok(tree('main')))
    await openDialog()
    await settle()
    expect([value(), tag()]).toEqual(['main', '그룹 기본'])
  })

  it('shows and sends the Group branch when only the project base name can be read', async () => {
    apiFake.on(OPTIONS_ROUTE, apiFake.ok(branchOptions([], 'main')))
    await openDialog()
    await settle()
    expect([value(), tag()]).toEqual(['feature', '그룹 기본'])
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ work_base_ref: 'feature' })])
  })
})
