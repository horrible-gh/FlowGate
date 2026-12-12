import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import SlotWriteWindow from '@/features/documentWindow/SlotWriteWindow.vue'
import { closeAllSlotWriteWindows, openSlotWriteWindow, slotWriteWindowList } from '@/features/documentWindow/slotWriteWindows'
import researchMessages from '@/features/designer/inspector/features/researchCard/messages'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const WRITE_ROUTE = 'POST /api/v1/flows/:flow/nodes/:node/slots/:slot/document'
const WRITE_PATH = '/api/v1/flows/f1/nodes/n1/slots/instruction/document'
const LOCALES = ['ko', 'en', 'ja'] as const
const STUB = { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } }

const writeRequests = () => apiFake.requests.filter((request) => request.method === 'POST')

beforeEach(() => {
  closeAllSlotWriteWindows()
})

describe('card line storage refusal', () => {
  it.each(LOCALES)('keeps the typed body and allows a retry after a 503 storage refusal (%s)', async (locale) => {
    const written = vi.fn()
    const reread = vi.fn()
    openSlotWriteWindow({ flowId: 'f1', nodeKey: 'n1', slot: 'instruction', docType: 'N', name: '지시서', cardTitle: '조사', nodeRunning: false, written, reread })
    const win = slotWriteWindowList()[0]
    apiFake.on(
      WRITE_ROUTE,
      httpError(503, { ok: false, error: { code: 'document_storage_unwritable', message: 'storage failed', params: {} } }),
      apiFake.ok({ ok: true, doc_id: 'd1', bound_as_result: false, line: null }, 201),
    )
    const { wrapper } = await mountApp(SlotWriteWindow, { props: { win }, stubs: STUB, locale })
    const editor = wrapper.get<HTMLTextAreaElement>('[data-test="slot-write-textarea"]')
    await editor.setValue('본문\nKeep this text')
    await wrapper.get('[data-test="slot-write-save"]').trigger('click')
    await waitUntil(() => expect(wrapper.get('[data-test="slot-write-notice"]').attributes('data-key')).toBe('document_storage_unwritable'))
    expect(editor.element.value).toBe('본문\nKeep this text')
    expect(wrapper.text()).toContain(i18n.global.t('gui.document_window.write.failure.document_storage_unwritable'))
    expect(slotWriteWindowList()).toHaveLength(1)
    await settle()
    expect(written).not.toHaveBeenCalled()
    expect(reread).not.toHaveBeenCalled()
    await wrapper.get('[data-test="slot-write-save"]').trigger('click')
    await waitUntil(() => expect(written).toHaveBeenCalledOnce())
    expect(writeRequests().map((request) => [request.path, request.body])).toEqual([
      [WRITE_PATH, { content: '본문\nKeep this text' }],
      [WRITE_PATH, { content: '본문\nKeep this text' }],
    ])
    expect(slotWriteWindowList()).toHaveLength(0)
  })
})

describe('kind name of the write window', () => {
  const KEY = 'gui.inspector.researchCard.slot.instruction'
  for (const locale of LOCALES) {
    i18n.global.mergeLocaleMessage(locale, { gui: { inspector: { researchCard: researchMessages[locale] } } })
  }
  const kind = (wrapper: { get: (selector: string) => { text: () => string } }) => wrapper.get('.slot-write-kind').text()
  const request = (extra: Record<string, unknown>) => ({
    flowId: 'f88', nodeKey: 'n1', slot: 'instruction', docType: 'N', name: '지시서', cardTitle: '조사 카드 제목', nodeRunning: false, ...extra,
  })

  it('translates the kind on a language switch and keeps the typed text and the card title', async () => {
    openSlotWriteWindow(request({ nameKey: KEY }))
    const win = slotWriteWindowList()[0]
    const { wrapper } = await mountApp(SlotWriteWindow, { props: { win }, stubs: STUB, locale: 'ko' })
    expect(kind(wrapper)).toContain('지시서')
    const editor = wrapper.get<HTMLTextAreaElement>('[data-test="slot-write-textarea"]')
    await editor.setValue('작성 중인 본문')
    i18n.global.locale.value = 'ja'
    await waitUntil(() => expect(kind(wrapper)).toContain('指示書'))
    expect(kind(wrapper)).not.toContain('지시서')
    i18n.global.locale.value = 'en'
    await waitUntil(() => expect(kind(wrapper)).toContain('Instruction'))
    expect(editor.element.value).toBe('작성 중인 본문')
    expect(wrapper.get('[data-test="slot-write-card"]').text()).toBe('조사 카드 제목')
    await settle()
    expect(writeRequests()).toEqual([])
  })

  it.each([
    ['no nameKey (an older caller)', {}],
    ['an unknown nameKey', { nameKey: 'gui.inspector.researchCard.slot.not_a_kind' }],
    ['a null nameKey', { nameKey: null }],
  ])('shows name as it came for %s, in any language', async (_label, extra) => {
    openSlotWriteWindow(request({ name: '사용자 종류', ...extra }))
    const win = slotWriteWindowList()[0]
    const { wrapper } = await mountApp(SlotWriteWindow, { props: { win }, stubs: STUB, locale: 'ja' })
    expect(kind(wrapper)).toContain('사용자 종류')
  })

  it('reopening the slot with or without a key is the same window that takes the key of the later request', () => {
    openSlotWriteWindow(request({}))
    openSlotWriteWindow(request({ nameKey: KEY }))
    expect(slotWriteWindowList()).toHaveLength(1)
    expect(slotWriteWindowList()[0].key).toBe(['f88', 'n1', 'instruction'].join('\n'))
    expect(slotWriteWindowList()[0].request.nameKey).toBe(KEY)
  })
})
