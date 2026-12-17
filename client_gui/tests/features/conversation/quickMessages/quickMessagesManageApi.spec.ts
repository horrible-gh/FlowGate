import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  checkQuickMessageInput,
  createChatQuickMessage,
  deleteChatQuickMessage,
  restoreChatQuickMessageOrder,
  saveChatQuickMessageOrder,
  updateChatQuickMessage,
  type QuickMessage,
} from '@/features/conversation/quickMessages/api'

// add / edit / delete / reorder go through the account quick message API (/api/v1/me/quick-messages).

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
  it('POSTs a quick message with title, kind and the row position, and returns the stored row', async () => {
    apiFake.on('POST /api/v1/me/quick-messages', apiFake.ok({ id: 9, title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sort_order: 4 }))
    const saved = await createChatQuickMessage({ title: ' 근거 ', message: ' 근거를 붙여 주세요. ', kind: 'sticky' }, 4)
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'POST', path: '/api/v1/me/quick-messages' })
    expect(apiFake.requests.at(-1)?.body).toEqual({
      title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sort_order: 4,
    })
    expect(saved).toEqual({ id: 9, title: '근거', message: '근거를 붙여 주세요.', kind: 'sticky', sortOrder: 4 })
  })

  it('PATCHes title, text and kind of one message', async () => {
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', apiFake.ok({ id: 3, title: '표로', message: '표로 정리', kind: 'once', sort_order: 2 }))
    const saved = await updateChatQuickMessage(3, { title: '표로', message: '표로 정리', kind: 'once' })
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'PATCH', path: '/api/v1/me/quick-messages/3' })
    expect(apiFake.requests.at(-1)?.body).toEqual({ title: '표로', message: '표로 정리', kind: 'once' })
    expect(saved.sortOrder).toBe(2)
  })

  it('rejects an answer without a usable row', async () => {
    apiFake.on('POST /api/v1/me/quick-messages', apiFake.ok({}))
    await expect(createChatQuickMessage({ title: 'a', message: 'b', kind: 'once' }, 1)).rejects.toThrow()
  })

  it('DELETEs a message; an already deleted one (404) counts as deleted, other failures reject', async () => {
    apiFake.on('DELETE /api/v1/me/quick-messages/:mid', apiFake.ok({ detail: 'deleted' }), notFound(), forbidden())
    await deleteChatQuickMessage(5)
    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'DELETE', path: '/api/v1/me/quick-messages/5' })
    await expect(deleteChatQuickMessage(5)).resolves.toBeUndefined()
    await expect(deleteChatQuickMessage(5)).rejects.toThrow()
  })
})

describe('saveChatQuickMessageOrder', () => {
  it('sends sort_order 1, 2, 3 only for the messages whose position changed', async () => {
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', apiFake.ok({}))
    await saveChatQuickMessageOrder([row(1, 1), row(2, 2), row(3, 3)], [3, 1, 2])
    const first = sentWith('PATCH')
    expect(first).toHaveLength(3)
    expect(first).toEqual(expect.arrayContaining([
      expect.objectContaining({ path: '/api/v1/me/quick-messages/3', body: { sort_order: 1 } }),
      expect.objectContaining({ path: '/api/v1/me/quick-messages/1', body: { sort_order: 2 } }),
      expect.objectContaining({ path: '/api/v1/me/quick-messages/2', body: { sort_order: 3 } }),
    ]))
    const before = apiFake.requests.length
    await saveChatQuickMessageOrder([row(1, 1), row(2, 2), row(3, 3)], [1, 3, 2])
    const second = apiFake.requests.slice(before).filter((r) => r.method === 'PATCH').map((r) => r.path).sort()
    expect(second).toEqual(['/api/v1/me/quick-messages/2', '/api/v1/me/quick-messages/3'])
  })

  it('rejects when one of the saves fails', async () => {
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', apiFake.ok({}), httpError(400, { detail: 'boom' }))
    await expect(saveChatQuickMessageOrder([row(1, 1), row(2, 2)], [2, 1])).rejects.toThrow()
  })

  it('rejects only after every request has finished, so none is still in flight when the caller undoes the save', async () => {
    const slow = apiFake.hold()
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', httpError(400, { detail: 'boom' }), slow.reply)
    let settled = false
    const saving = saveChatQuickMessageOrder([row(1, 1), row(2, 2)], [2, 1])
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
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', apiFake.ok({}))
    await restoreChatQuickMessageOrder([row(1, 1), row(2, 5), row(3, 7)])
    const sent = sentWith('PATCH')
    expect(sent).toHaveLength(3)
    expect(sent).toEqual(expect.arrayContaining([
      expect.objectContaining({ path: '/api/v1/me/quick-messages/1', body: { sort_order: 1 } }),
      expect.objectContaining({ path: '/api/v1/me/quick-messages/2', body: { sort_order: 5 } }),
      expect.objectContaining({ path: '/api/v1/me/quick-messages/3', body: { sort_order: 7 } }),
    ]))
  })

  it('still writes the other rows when one fails, then rejects', async () => {
    apiFake.on('PATCH /api/v1/me/quick-messages/:mid', httpError(400, { detail: 'boom' }), apiFake.ok({}))
    await expect(restoreChatQuickMessageOrder([row(1, 1), row(2, 2), row(3, 3)])).rejects.toThrow()
    expect(sentWith('PATCH')).toHaveLength(3)
  })
})
