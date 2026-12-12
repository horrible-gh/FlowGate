import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  beginSession, endSession, expectNoForeignWrites, go, mounted, open, patches, path, start, type as typeInto, unloadHeld,
} from '@testkit/seed/features/settings/views/systemSession'
import { serveUsers } from '@testkit/seed/features/settings/views/usersServer'
import { settle } from '@testkit/time/settle'
import { apiFake } from '@testkit/network/apiFake'

// v02test.0186 F186-8: the general screen saves each line when its field is left, so it has no
// 「저장하지 않은 변경」 question any more — neither on a move to another screen nor on a refresh / tab close.
// (System Agent keeps its own question; see its specs.)

const GENERAL = '/settings/system/general'
const USERS = '/settings/manage/users'
const SCRATCH = '[data-setting="scratch_ttl"] [data-testid="setting-input"]'
const UPLOAD = '[data-setting="attach_upload_max_mb"] [data-testid="setting-input"]'
const WORK = '[data-setting="flow_work_dir"] [data-testid="setting-input"]'
const QUESTION = '[data-testid="leave-confirm"]'

let server: GeneralServer

beforeEach(async () => {
  await beginSession()
  server = serveGeneral()
  serveUsers()
  // The settings overview reads the agent status for its attention list.
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

describe('leaving the general screen', () => {
  it('a typed value that was never left → Users: no question, the move goes through', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    await typeInto(w, UPLOAD, '12')
    await typeInto(w, WORK, '/srv/fg/work')
    expect(w.find(QUESTION).exists()).toBe(false)
    const move = await start(USERS)
    await move.done
    await settle(3)
    expect(path()).toBe(USERS)
    expect(mounted().find(QUESTION).exists()).toBe(false)
    expect(server.stored('attach_upload_max_mb')).toBe('20')
  })

  it('refresh / tab close is never held', async () => {
    const w = await open(GENERAL)
    expect(unloadHeld()).toBe(false)
    await typeInto(w, UPLOAD, '12')
    expect(unloadHeld()).toBe(false)
    await typeInto(w, SCRATCH, '6')
    expect(unloadHeld()).toBe(false)
  })

  it('a save still out does not hold the move', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '12')
    const out = server.holdNextPatch()
    await w.get(UPLOAD).trigger('blur')
    await settle(3)
    expect(unloadHeld()).toBe(false)
    await go(USERS)
    expect(path()).toBe(USERS)
    expect(mounted().find(QUESTION).exists()).toBe(false)
    out.release()
    await settle(5)
    expect(patches()).toEqual([{ updates: { attach_upload_max_mb: '12' } }])
    expect(server.stored('attach_upload_max_mb')).toBe('12')
  })

  it('the screen draws no question dialog at all', async () => {
    const w = await open(GENERAL, true)
    expect(w.find(QUESTION).exists()).toBe(false)
    expect(document.querySelector(QUESTION)).toBeNull()
    expect(w.find('[data-testid="leave-stay"]').exists()).toBe(false)
    expect(w.find('[data-testid="leave-discard"]').exists()).toBe(false)
  })
})
