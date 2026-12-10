import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { click, createRequests, openDialog, serveFlowCreate } from '@testkit/seed/features/designer/fileMenu/flowCreateDialog'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  serveFlowCreate()
})
afterEach(() => {
  setCurrentUser(null)
})

describe('the requirement card is made by the server on create', () => {
  it('the dialog given with-requirement (the desktop Shell) sends with_requirement: true', async () => {
    await openDialog({ withRequirement: true })
    await settle()
    await click('submit')
    expect(createRequests()).toEqual([expect.objectContaining({ title: '새 플로우', with_requirement: true })])
  })

  it('the dialog without it (the mobile picker) sends no with_requirement', async () => {
    await openDialog()
    await settle()
    await click('submit')
    expect(createRequests()).toHaveLength(1)
    expect(createRequests()[0]).not.toHaveProperty('with_requirement')
  })
})
