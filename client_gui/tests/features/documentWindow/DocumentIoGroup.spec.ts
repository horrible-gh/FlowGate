// The document group draws its buttons from the document read, reads it again on the project events it hears, and
// keeps its upload off when its line says so.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import DocumentIoGroup from '@/features/documentWindow/DocumentIoGroup.vue'
import { documentIoDownload, documentIoForget, documentIoInfo, documentIoLeave, resetDocumentIo } from '@/features/documentWindow/documentIo'
import { resetDocumentEditRegistry } from '@/features/documentWindow/documentEditRegistry'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { forbidden, notFound, serverError } from '@testkit/network/httpErrors'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const DOC = 'flowgate.v02.0068.0008-TR'
const GROUP = 'flowgate.v02.0068'
const READ = 'GET /api/v1/documents/:doc'
const DOWNLOAD = 'GET /api/v1/document/:doc/download'
const CONTEXT = { projectId: 'flowgate', groupId: GROUP }

const info = (isEditable = true) => ({
  doc_id: DOC,
  project_id: 'flowgate',
  group_id: GROUP,
  is_editable: isEditable,
  download_available: true,
})
const failures: Record<number, () => Reply> = { 403: () => forbidden(), 404: () => notFound(), 500: () => serverError() }

let clock: FakeClock
let frames: ProjectEventFrames

beforeEach(() => {
  resetDocumentEditRegistry()
  resetDocumentIo()
  clock = fakeClock()
  frames = projectEventFrames(eventSourceFake())
})

afterEach(() => {
  resetDocumentEditRegistry()
  resetDocumentIo()
})

async function draw(props: Record<string, unknown> = CONTEXT): Promise<VueWrapper> {
  const { wrapper } = await mountApp(DocumentIoGroup, { props: { docId: DOC, ...props } })
  return wrapper as unknown as VueWrapper
}

async function signal(kind: 'doc' | 'flow' | 'resync'): Promise<void> {
  if (kind === 'resync') frames.reconnect()
  else if (kind === 'flow') frames.emit('group_view_refresh', { groupId: GROUP })
  else frames.emit('document_explorer_refresh', { docId: DOC })
  await clock.advance(200)
  await settle()
}

describe('the information read decides the buttons, not the subscription', () => {
  it.each([403, 404, 500].flatMap((status) => ['doc', 'flow', 'resync'].map((kind) => [status, kind] as const)))(
    'initial %i recovers on %s using parent context',
    async (status, kind) => {
      const read = apiFake.on(READ, failures[status](), apiFake.ok(info()))
      await draw()
      frames.open()
      await waitUntil(() => expect(documentIoInfo(DOC).state).toBe(status === 403 ? 'DENIED' : status === 404 ? 'GONE' : 'ERROR'))
      expect(frames.connections()).toHaveLength(1)
      await signal(kind)
      expect(read.requests).toHaveLength(2)
      await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
    },
  )

  it.each([403, 404])('keeps learned context after a download %i and resync restores permission', async (status) => {
    // A 404 on download is checked with one more read of the document; a 403 is final.
    const read = apiFake.on(READ, apiFake.ok(info()), ...(status === 404 ? [failures[404]()] : []), apiFake.ok(info()))
    apiFake.on(DOWNLOAD, failures[status]())
    await draw({})
    await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
    frames.open()
    await documentIoDownload(DOC)
    expect(documentIoInfo(DOC).record).toBeNull()
    expect(frames.connections()).toHaveLength(1)
    await signal('resync')
    expect(read.requests.length).toBeGreaterThanOrEqual(2)
    await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
  })
})

describe('a line keeps its upload off with the given reason', () => {
  it('turns upload off with the given tooltip whatever the document allows; download stays; without the prop it is as before', async () => {
    apiFake.on(READ, apiFake.ok(info()))
    const wrapper = await draw({ ...CONTEXT, uploadOff: 'made again by the server' })
    await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
    await settle()
    const upload = (): HTMLButtonElement => wrapper.get('[data-test="document-io-upload"]').element as HTMLButtonElement
    expect(upload().disabled).toBe(true)
    expect(wrapper.get('.document-io-slot').attributes('title')).toBe('made again by the server')
    expect((wrapper.get('[data-test="document-io-download"]').element as HTMLButtonElement).disabled).toBe(false)
    await wrapper.setProps({ uploadOff: null })
    await waitUntil(() => expect(upload().disabled).toBe(false))
  })
})

describe('the buttons read the document again after their cache is reset', () => {
  it.each(['leave', 'forget'])('%s starts a new read without close or document-id change', async (kind) => {
    const read = apiFake.on(READ, apiFake.ok(info()), apiFake.ok(info(false)))
    const wrapper = await draw()
    await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
    const element = wrapper.element
    if (kind === 'leave') documentIoLeave()
    else documentIoForget()
    await waitUntil(() => expect(read.requests).toHaveLength(2))
    expect(wrapper.element).toBe(element)
    await waitUntil(() => expect(documentIoInfo(DOC).state).toBe('READY'))
    await waitUntil(() => expect((wrapper.get('[data-test="document-io-upload"]').element as HTMLButtonElement).disabled).toBe(true))
  })
})
