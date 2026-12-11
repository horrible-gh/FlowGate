import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { apiFake } from '@testkit/network/apiFake'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { nameConflict, shotAndNotes } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { uploadRequests } from '@testkit/seed/features/flowAttachments/windowRequests'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const POST_UPLOAD = 'POST /api/v1/flows/:flow/attachments'

describe('name conflict of an upload in the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('asks in the window and sends the exact existing hash and key for an overwrite', async () => {
    attachmentServer(shotAndNotes())
    apiFake.on(POST_UPLOAD, nameConflict('existing', 'old'), apiFake.ok({}))
    const { wrapper, view } = await mountWindow()
    const file = new File(['replacement'], 'notes.md')
    view.add([file])
    await waitUntil(() => { expect(wrapper.find('[data-test="flow-attachment-conflict"]').exists()).toBe(true) })
    const card = wrapper.get('[data-test="flow-attachment-conflict"]')
    expect(card.get('h3').text()).toBe('이름 중복')
    expect(card.findAll('button').map((button) => button.text())).toEqual(['취소', '양쪽 보존', '덮어쓰기'])
    await card.get('[data-conflict="overwrite"]').trigger('click')
    await waitUntil(() => { expect(uploadRequests()).toHaveLength(2) })
    expect(uploadRequests()).toEqual([
      { flow: 'A', form: { file, conflict: 'ask' } },
      { flow: 'A', form: { file, conflict: 'overwrite', key: 'existing', expected_sha256: 'old' } },
    ])
  })

  it('uploads both files without an overwrite target when keep both is chosen', async () => {
    attachmentServer(shotAndNotes())
    apiFake.on(POST_UPLOAD, nameConflict('existing', 'old'), apiFake.ok({}))
    const { wrapper, view } = await mountWindow()
    const file = new File(['other'], 'notes.md')
    view.add([file])
    await waitUntil(() => { expect(wrapper.find('[data-test="flow-attachment-conflict"]').exists()).toBe(true) })
    await wrapper.get('[data-conflict="keep_both"]').trigger('click')
    await waitUntil(() => { expect(uploadRequests()).toHaveLength(2) })
    await settle(2)
    expect(uploadRequests()).toEqual([
      { flow: 'A', form: { file, conflict: 'ask' } },
      { flow: 'A', form: { file, conflict: 'keep_both' } },
    ])
  })
})
