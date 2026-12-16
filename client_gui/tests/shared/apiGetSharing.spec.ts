import { describe, expect, it } from 'vitest'
import { deleteRequest, getRequest, patchRequest, postRequest, putRequest } from '@shared/api'
import { apiFake } from '@testkit/network/apiFake'
import { conflict } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

// Deleting a workspace showed the "deleted" message but the list still held it: the delete starts a permission round
// that reads the workspace list in the same tick, and the read could be handed the still pending list read from before
// the delete. After any write settles, a later read must go to the server again.

const LIST = '/api/v1/workspaces'
const GET_LIST = `GET ${LIST}`

describe('a settled write ends the sharing of reads already on the wire', () => {
  it('does not hand the read after a delete the list read that was sent before the delete answered', async () => {
    const earlier = apiFake.hold()
    const later = apiFake.hold()
    apiFake.on(GET_LIST, earlier.reply, later.reply)
    apiFake.on('DELETE /api/v1/workspaces/test', apiFake.ok({ ok: true }))

    const stale = getRequest(LIST)
    await deleteRequest('/api/v1/workspaces/test')
    const fresh = getRequest(LIST)
    await settle()

    expect(apiFake.sequence()).toEqual([GET_LIST, 'DELETE /api/v1/workspaces/test', GET_LIST])
    // The old read answers last with the list from before the delete, and it still goes to its own caller only.
    earlier.release(apiFake.ok({ items: ['default', 'test'] }))
    later.release(apiFake.ok({ items: ['default'] }))
    expect((await stale).data).toEqual({ items: ['default', 'test'] })
    expect((await fresh).data).toEqual({ items: ['default'] })
  })

  it.each([
    ['POST', '/api/v1/workspaces', () => postRequest('/api/v1/workspaces', {}), apiFake.ok({})],
    ['PUT', '/api/v1/workspaces/a', () => putRequest('/api/v1/workspaces/a', {}), apiFake.ok({})],
    ['PATCH', '/api/v1/workspaces/a', () => patchRequest('/api/v1/workspaces/a', {}), apiFake.ok({})],
    ['DELETE', '/api/v1/workspaces/b', () => deleteRequest('/api/v1/workspaces/b'), conflict()],
  ])('does not share a list read sent before a %s write settled with the one sent after it', async (method, url, write, reply) => {
    const earlier = apiFake.hold()
    const later = apiFake.hold()
    apiFake.on(GET_LIST, earlier.reply, later.reply)
    apiFake.on(`${method} ${url}`, reply)

    const before = getRequest(LIST)
    await write().catch(() => undefined)
    const after = getRequest(LIST)
    await settle()

    expect(apiFake.sequence()).toEqual([GET_LIST, `${method} ${url}`, GET_LIST])
    earlier.release(apiFake.ok({ n: 1 }))
    later.release(apiFake.ok({ n: 2 }))
    expect((await before).data).toEqual({ n: 1 })
    expect((await after).data).toEqual({ n: 2 })
  })

  it('still shares identical reads with no write in between, and the old call settling keeps the new entry', async () => {
    const earlier = apiFake.hold()
    const later = apiFake.hold()
    apiFake.on(GET_LIST, earlier.reply, later.reply)
    apiFake.on('DELETE /api/v1/workspaces/x', apiFake.ok({}))

    const first = getRequest(LIST)
    const second = getRequest(LIST)
    await settle()
    expect(apiFake.sequence()).toEqual([GET_LIST])

    await deleteRequest('/api/v1/workspaces/x')
    const third = getRequest(LIST)
    await settle()
    // The call from before the delete settles; the call from after it must stay shareable.
    earlier.release(apiFake.ok({ n: 'old' }))
    const answer = await first
    expect(answer.data).toEqual({ n: 'old' })
    expect(await second).toBe(answer)

    const fourth = getRequest(LIST)
    await settle()
    expect(apiFake.sequence().filter((line) => line.startsWith('GET'))).toHaveLength(2)
    later.release(apiFake.ok({ n: 'new' }))
    const newAnswer = await third
    expect(newAnswer.data).toEqual({ n: 'new' })
    expect(await fourth).toBe(newAnswer)
  })
})
