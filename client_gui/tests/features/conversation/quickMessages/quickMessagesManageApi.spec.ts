import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import {
  checkQuickMessageInput,
  createChatQuickMessage,
  deleteChatQuickMessage,
  fetchCanEditQuickMessages,
  restoreChatQuickMessageOrder,
  saveChatQuickMessageOrder,
  updateChatQuickMessage,
  type QuickMessage,
} from '@/features/conversation/quickMessages/api'

// flowgate.v02test.0072 card 3: add / edit / delete / reorder go through the existing project message API.
beforeEach(() => { resetCapabilities() })

const row = (id: number, sortOrder: number): QuickMessage => ({ id, title: `t${id}`, message: `m${id}`, kind: 'once', sortOrder })
const sentWith = (method: string) => apiFake.requests.filter((r) => r.method === method)

describe('checkQuickMessageInput', () => {
  it('refuses a blank title, a title over 12 characters and a blank text', () => {
    expect(checkQuickMessageInput({ title: '  ', message: '문구', kind: 'once' })).toBe('title')
    expect(checkQuickMessageInput({ title: '열두글자를넘는아주아주긴제목', message: '문구', kind: 'once' })).toBe('title')
    expect(checkQuickMessageInput({ title: '제목', message: '  \
 ', kind: 'once' })).toBe('message')
    expect(checkQuickMessageInput({ title: '열두글자제목이에요오오오', message: '문구', kind: 'sticky' })).toBeNull()
    expect(checkQuickMessageInput({ title: '제목', message: '문구', kind: 'sticky' })).toBeNull()
  })
})

describe('create / update / delete', () => {
  it('POSTs a chat message with title, kind and the row position, and returns the stored row', async () => {
    apiFake.on('POST /api/v1/projects/:id/messages', apiFake.ok({ id: 9, project_id: 'p 1', usage: 'chat', title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sort_order: 4 }))
    const saved = await createChatQuickMessage('p 1', { title: ' 근거 ', message: ' 근거를 붙여 주세요. ', kind: 'sticky' }, 4)
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'POST', path: '/api/v1/projects/p%201/messages' })
    expect(apiFake.requests.at(-1)?.body).toEqual({
      usage: 'chat', title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sort_order: 4,
    })
    expect(saved).toEqual({ id: 9, title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sortOrder: 4 })
  })

  it('PATCHes title, text and kind of one message', async () => {
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', apiFake.ok({ id: 3, title: '표로', message: '표로 정리', kind: 'once', sort_order: 2 }))
    const saved = await updateChatQuickMessage('p', 3, { title: '표로', message: '표로 정리', kind: 'once' })
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'PATCH', path: '/api/v1/projects/p/messages/3' })
    expect(apiFake.requests.at(-1)?.body).toEqual({ title: '표로', message: '표로 정리', kind: 'once' })
    expect(saved.sortOrder).toBe(2)
  })

  it('rejects an answer without a usable row', async () => {
    apiFake.on('POST /api/v1/projects/:id/messages', apiFake.ok({}))
    await expect(createChatQuickMessage('p', { title: 'a', message: 'b', kind: 'once' }, 1)).rejects.toThrow()
  })

  it('DELETEs a message; an already deleted one (404) counts as deleted, other failures reject', async () => {
    apiFake.on('DELETE /api/v1/projects/:id/messages/:mid', apiFake.ok({ detail: 'deleted' }), notFound(), forbidden())
    await deleteChatQuickMessage('p', 5)
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'DELETE', path: '/api/v1/projects/p/messages/5' })
    await expect(deleteChatQuickMessage('p', 5)).resolves.toBeUndefined()
    await expect(deleteChatQuickMessage('p', 5)).rejects.toThrow()
  })
})

describe('saveChatQuickMessageOrder', () => {
  it('sends sort_order 1, 2, 3 only for the messages whose position changed', async () => {
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', apiFake.ok({}))
    await saveChatQuickMessageOrder('p', [row(1, 1), row(2, 2), row(3, 3)], [3, 1, 2])
    const first = sentWith('PATCH')
    expect(first).toHaveLength(3)
    expect(first).toEqual(expect.arrayContaining([
      expect.objectContaining({ path: '/api/v1/projects/p/messages/3', body: { sort_order: 1 } }),
      expect.objectContaining({ path: '/api/v1/projects/p/messages/1', body: { sort_order: 2 } }),
      expect.objectContaining({ path: '/api/v1/projects/p/messages/2', body: { sort_order: 3 } }),
    ]))
    const before = apiFake.requests.length
    await saveChatQuickMessageOrder('p', [row(1, 1), row(2, 2), row(3, 3)], [1, 3, 2])
    const second = apiFake.requests.slice(before).filter((r) => r.method === 'PATCH').map((r) => r.path).sort()
    expect(second).toEqual(['/api/v1/projects/p/messages/2', '/api/v1/projects/p/messages/3'])
  })

  it('rejects when one of the saves fails', async () => {
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', apiFake.ok({}), httpError(400, { detail: 'boom' }))
    await expect(saveChatQuickMessageOrder('p', [row(1, 1), row(2, 2)], [2, 1])).rejects.toThrow()
  })

  it('rejects only after every request has finished, so none is still in flight when the caller undoes the save', async () => {
    const slow = apiFake.hold()
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', httpError(400, { detail: 'boom' }), slow.reply)
    let settled = false
    const saving = saveChatQuickMessageOrder('p', [row(1, 1), row(2, 2)], [2, 1])
      .then(() => 'ok', () => 'failed')
      .then((outcome) => { settled = true; return outcome })
    await settle(3)
    expect(settled).toBe(false)
    slow.release(apiFake.ok({}))
    expect(await saving).toBe('failed')
  })
})

describe('restoreChatQuickMessageOrder', () => {
  it('writes the old sort_order of every row back, whatever was stored before', async () => {
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', apiFake.ok({}))
    await restoreChatQuickMessageOrder('p', [row(1, 1), row(2, 5), row(3, 7)])
    const sent = sentWith('PATCH')
    expect(sent).toHaveLength(3)
    expect(sent).toEqual(expect.arrayContaining([
      expect.objectContaining({ path: '/api/v1/projects/p/messages/1', body: { sort_order: 1 } }),
      expect.objectContaining({ path: '/api/v1/projects/p/messages/2', body: { sort_order: 5 } }),
      expect.objectContaining({ path: '/api/v1/projects/p/messages/3', body: { sort_order: 7 } }),
    ]))
  })

  it('still writes the other rows when one fails, then rejects', async () => {
    apiFake.on('PATCH /api/v1/projects/:id/messages/:mid', httpError(400, { detail: 'boom' }), apiFake.ok({}))
    await expect(restoreChatQuickMessageOrder('p', [row(1, 1), row(2, 2), row(3, 3)])).rejects.toThrow()
    expect(sentWith('PATCH')).toHaveLength(3)
  })
})

describe('fetchCanEditQuickMessages', () => {
  const answer = (refused: Record<string, { reason: string; minimum_role?: string }> = {}) => apiFake.ok({ project_id: 'p', capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer', refused) })

  it('asks the server\'s capabilities for the project (not the rbac my-permissions route) and answers project.settings.edit', async () => {
    apiFake.on('GET /api/v1/projects/:id/capabilities', answer())
    expect(await fetchCanEditQuickMessages('p 1')).toBe(true)
    expect(apiFake.requests.at(-1)?.path).toBe('/api/v1/projects/p%201/capabilities')
    expect(apiFake.requests.some((r) => r.path.includes('my-permissions'))).toBe(false)
  })

  it('is false when the server refuses project.settings.edit, whatever the role is called', async () => {
    apiFake.on('GET /api/v1/projects/:id/capabilities', answer({ 'project.settings.edit': { reason: 'role_limit', minimum_role: 'role_admin' } }))
    expect(await fetchCanEditQuickMessages('p2')).toBe(false)
  })

  it('reads again on every call (the person may have been given or lost the role)', async () => {
    apiFake.on('GET /api/v1/projects/:id/capabilities',
      answer({ 'project.settings.edit': { reason: 'role_limit' } }),
      answer())
    expect(await fetchCanEditQuickMessages('p3')).toBe(false)
    expect(await fetchCanEditQuickMessages('p3')).toBe(true)
  })

  it('is false on a malformed answer and on any failure', async () => {
    apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({}), forbidden())
    expect(await fetchCanEditQuickMessages('p4')).toBe(false)
    expect(await fetchCanEditQuickMessages('p5')).toBe(false)
  })
})
