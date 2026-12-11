import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { serveGeneral, type GeneralServer } from '@testkit/seed/features/settings/views/generalServer'
import {
  ADMIN, beginSession, calls, click, endSession, expectNoForeignWrites, forgetWrapper, go, mounted, open, patches, path, start,
  type as typeInto, unloadHeld,
} from '@testkit/seed/features/settings/views/systemSession'
import { serveUsers } from '@testkit/seed/features/settings/views/usersServer'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { apiFake } from '@testkit/network/apiFake'

// Leaving the general screen with a change that is not saved asks first; saved or untouched screens leave freely.

const GENERAL = '/settings/system/general'
const USERS = '/settings/manage/users'
const SCRATCH = '[data-testid="scratch-value"]'
const SCRATCH_SAVE = '[data-testid="scratch-save"]'
const UPLOAD = '[data-testid="attach-upload-value"]'
const UPLOAD_SAVE = '[data-testid="attach-upload-save"]'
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

describe('leaving the general screen with unsaved changes', () => {
  it('Scratch edited → Users: asks first; staying keeps the screen and the input, sends nothing', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    await w.get('[data-testid="scratch-unit"]').setValue('hour')
    const before = [...calls()]
    const move = await start(USERS)
    expect(w.find(QUESTION).exists()).toBe(true)
    expect(path()).toBe(GENERAL)
    await click(w, '[data-testid="leave-stay"]')
    await move.done
    expect(w.find(QUESTION).exists()).toBe(false)
    expect(path()).toBe(GENERAL)
    expect((w.get(SCRATCH).element as HTMLInputElement).value).toBe('6')
    expect((w.get('[data-testid="scratch-unit"]').element as HTMLSelectElement).value).toBe('hour')
    // no request at all, no PATCH
    expect(calls()).toEqual(before)
    expect([server.stored('scratch_ttl_value'), server.stored('scratch_ttl_unit')]).toEqual(['7', 'day'])
  })

  it('upload limit edited → overview: leaving without saving leaves; nothing is saved', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '12')
    const move = await start('/settings')
    expect(w.get(QUESTION).text()).toContain('저장하지 않은 변경이 있습니다')
    await click(w, '[data-testid="leave-discard"]')
    await move.done
    await settle(3)
    expect(path()).toBe('/settings')
    expect(patches()).toEqual([])
    expect(server.stored('attach_upload_max_mb')).toBe('20')
  })

  it('after a confirmed save the move goes straight through (no question)', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    await click(w, SCRATCH_SAVE)
    await typeInto(w, UPLOAD, '12')
    await click(w, UPLOAD_SAVE)
    expect(unloadHeld()).toBe(false)
    await go(USERS)
    expect(path()).toBe(USERS)
    expect(mounted().find(QUESTION).exists()).toBe(false)
  })

  it('an untouched screen leaves without a question', async () => {
    await open(GENERAL)
    expect(unloadHeld()).toBe(false)
    await go('/settings')
    expect(path()).toBe('/settings')
  })

  it('refresh / tab close: the browser question is asked while unsaved, not once saved', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '12')
    expect(unloadHeld()).toBe(true)
    await click(w, UPLOAD_SAVE)
    expect(unloadHeld()).toBe(false)
    await typeInto(w, SCRATCH, '6')
    expect(unloadHeld()).toBe(true)
    w.unmount()
    forgetWrapper()
    // the listener goes with the view
    expect(unloadHeld()).toBe(false)
  })

  it('a save still out counts as unsaved: the question says it is not cancelled; after it settles the move is free', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    const out = server.holdNextPatch()
    await w.get(SCRATCH_SAVE).trigger('click')
    await settle(3)
    const move = await start(USERS)
    expect(w.find('[data-testid="leave-saving"]').exists()).toBe(true)
    await click(w, '[data-testid="leave-stay"]')
    await move.done
    out.release()
    await settle(5)
    expect(w.find('[data-testid="scratch-saved"]').exists()).toBe(true)
    expect(patches()).toHaveLength(1)
    await go(USERS)
    expect(path()).toBe(USERS)
  })

  it('losing the administrator role is not held: the screen goes to the overview at once, no question', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    await settle(5)
    expect(path()).toBe('/settings')
    expect(w.find(QUESTION).exists()).toBe(false)
    expect(w.find('[data-panel="system-general"]').exists()).toBe(false)
    expect(patches()).toEqual([])
  })

  it('a question already open gives way when the session ends (signed out): the screen is removed', async () => {
    const w = await open(GENERAL)
    await typeInto(w, UPLOAD, '12')
    const move = await start(USERS)
    expect(w.find(QUESTION).exists()).toBe(true)
    setCurrentUserWithCaps(null)
    await settle(5)
    await move.done
    await settle(3)
    expect(path()).toBe('/settings')
    expect(w.find('[data-panel="system-general"]').exists()).toBe(false)
    expect(w.find(QUESTION).exists()).toBe(false)
    expect(unloadHeld()).toBe(false)
    expect(patches()).toEqual([])
  })

  it('without a token (signed out elsewhere) a refresh / close is not held', async () => {
    const w = await open(GENERAL)
    await typeInto(w, SCRATCH, '6')
    expect(unloadHeld()).toBe(true)
    delete window.__accessToken__
    sessionStorage.removeItem('fg_access_token')
    expect(unloadHeld()).toBe(false)
    expect(w.find(QUESTION).exists()).toBe(false)
  })
})
