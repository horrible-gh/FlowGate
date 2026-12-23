import { beforeEach, describe, expect, it } from 'vitest'
import { serverError } from '@testkit/network/httpErrors'
import { apiFake } from '@testkit/network/apiFake'
import {
  qnaMountTab,
  qnaAsk,
  qnaAskButton,
  qnaAskFailure,
  qnaAskInput,
  qnaAskValue,
  qnaIds,
  qnaItemEl,
  qnaOpenWindow,
} from '@testkit/seed/features/designer/inspector/features/qna/qnaTabScreen'
import { qnaDoc, qnaEmptyDoc, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaCardLine, qnaEmptyTarget, qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaAiButton, qnaAiWaiting, qnaFieldOf, qnaIsDisabled, qnaSend, qnaWindowHas, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

const SUPERSEDING_DOC = 'flowgate.v02.0048.0015-TR'
const OTHER_LINE_DOC = 'flowgate.v02.0048.0013-TR'

let server: ReturnType<typeof qnaServer>

beforeEach(() => {
  server = qnaServer()
})

describe('the question line', () => {
  it('sits at the top of the tab above the questions, a field and the plus icon named for registering a question', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    const root = wrapper.get('[data-test="inspector-qna"]').element
    expect(root.firstElementChild?.getAttribute('data-test')).toBe('qna-ask')
    expect(qnaAskInput(wrapper).attributes('placeholder')).toBe('질문 입력')
    expect(qnaAskInput(wrapper).attributes('aria-label')).toBe('질문 등록')
    const plus = qnaAskButton(wrapper)
    expect([plus.attributes('data-icon'), plus.attributes('aria-label'), plus.attributes('title'), plus.text()]).toEqual(['add', '질문 등록', '질문 등록', ''])
    expect(qnaIds(wrapper)).toEqual([10, 13, 12, 11])
  })

  it('shows only the line for a document without questions, with no empty or no-document sentence', async () => {
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="inspector-pane-state"]').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
    for (const word of ['질문 없음', '질문이 없습니다', '연결된 문서']) expect(wrapper.html()).not.toContain(word)
  })

  it('keeps [+] closed while the text is blank', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(qnaIsDisabled(qnaAskButton(wrapper))).toBe(true)
    await qnaAskInput(wrapper).setValue('   ')
    expect(qnaIsDisabled(qnaAskButton(wrapper))).toBe(true)
    await qnaAskInput(wrapper).setValue('질문')
    expect(qnaIsDisabled(qnaAskButton(wrapper))).toBe(false)
  })
})

describe('asking: register the question only', () => {
  it('registers the trimmed question as a person with [+], then reads again, and asks no AI', async () => {
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    const before = apiFake.requests.length
    await qnaAsk(wrapper, '  완료 기준은 무엇인가요?  ')
    expect(server.asks()).toHaveLength(1)
    expect(server.asks()[0]).toMatchObject({
      method: 'POST',
      path: `/api/v1/q/${qnaEmptyDoc}/questions`,
      body: { asker_kind: 'human', questions: [{ body: '완료 기준은 무엇인가요?' }] },
    })
    expect(server.aiRequests()).toEqual([])
    // The question first, then the questions, the AI run and the document read again.
    const after = apiFake.sequence().slice(before)
    expect(after[0]).toBe(`POST /api/v1/q/${qnaEmptyDoc}/questions`)
    expect(after.slice(1).sort()).toEqual(['GET /api/v1/ai-invoke/active', `GET /api/v1/documents/${qnaEmptyDoc}`, `GET /api/v1/q/${qnaEmptyDoc}`])
    expect(qnaIds(wrapper)).toEqual([31])
    expect(qnaItemEl(wrapper, 31).attributes('data-state')).toBe('open')
    expect(qnaItemEl(wrapper, 31).get('[data-test="qna-item-title"]').text()).toBe('완료 기준은 무엇인가요?')
    expect(qnaItemEl(wrapper, 31).get('[data-test="qna-item-asker"]').attributes('data-side')).toBe('human')
    expect(qnaAskValue(wrapper)).toBe('')
    expect(qnaAskFailure(wrapper).exists()).toBe(false)
    // The registered question offers its AI line (in its window) and waits for nobody yet.
    await qnaOpenWindow(wrapper, 31)
    expect(qnaAiButton(31).exists()).toBe(true)
    expect(qnaAiWaiting(31).exists()).toBe(false)
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(false)
  })

  it('sends with Enter like [+], and not with the Enter that ends an IME composition', async () => {
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    await qnaAskInput(wrapper).setValue('한글 질문')
    await qnaAskInput(wrapper).trigger('keydown', { key: 'Enter', isComposing: true })
    await qnaAskInput(wrapper).trigger('keydown', { key: 'Enter', keyCode: 229 })
    await settle(3)
    expect(server.asks()).toEqual([])
    await qnaAskInput(wrapper).trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(server.asks()).toHaveLength(1)
    expect(server.asks()[0]!.body).toEqual({ asker_kind: 'human', questions: [{ body: '한글 질문' }] })
    expect(server.aiRequests()).toEqual([])
  })

  it('sends nothing for Enter on a blank line', async () => {
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    await qnaAskInput(wrapper).trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(server.asks()).toEqual([])
  })

  it('closes the line with the reason as the tooltip while the question is on its way, and a second click sends nothing', async () => {
    const release = server.holdNext('ask')
    const { wrapper } = await qnaMountTab(qnaEmptyTarget())
    await qnaAskInput(wrapper).setValue('질문')
    await qnaAskButton(wrapper).trigger('click')
    await settle(3)
    expect(qnaIsDisabled(qnaAskButton(wrapper))).toBe(true)
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(true)
    expect(qnaAskButton(wrapper).attributes('title')).toBe('질문을 보내는 중입니다.')
    expect(qnaAskButton(wrapper).attributes('data-busy')).toBe('true')
    await qnaAskButton(wrapper).trigger('click')
    expect(server.asks()).toHaveLength(1)
    release()
    await settle(3)
    expect(qnaIds(wrapper)).toEqual([31])
  })

  it('keeps the flow where an AI asks and the user answers', async () => {
    const { wrapper } = await qnaMountTab(qnaTarget())
    // Answered in the question's window.
    expect(qnaItemEl(wrapper, 10).find('[data-test="qna-answer-form"]').exists()).toBe(false)
    await qnaOpenWindow(wrapper, 10)
    expect(qnaWindowHas(10, 'qna-window-form')).toBe(true)
    await qnaWrite(10, '코드 품질만')
    expect(qnaFieldOf(10).value).toBe('코드 품질만')
    await qnaSend(10)
    expect(server.answers()).toHaveLength(1)
    expect(server.answers()[0]).toMatchObject({ path: `/api/v1/q/${qnaDoc}/items/10/answers`, body: { body: '코드 품질만', author_kind: 'human', selected_option_ids: [] } })
    expect(server.asks()).toEqual([])
    expect(server.aiRequests()).toEqual([])
    expect(qnaItemEl(wrapper, 10).attributes('data-state')).toBe('answered')
    // An answered question has no AI line.
    expect(qnaWindowHas(10, 'qna-window-ai')).toBe(false)
  })
})

// Asking is not changed by the rules of the body: the line stays while answering and the AI line are closed.
describe('asking while the body of the document cannot be checked', () => {
  it.each([
    ['an unreadable body', [qnaCardLine(qnaDoc, { bodyState: 'file_not_found' })], [10, 13, 12, 11]],
    ['a blank body', [qnaCardLine(qnaDoc, { hasBody: false })], [10, 13, 12, 11]],
    ['a body not sent', [qnaCardLine(qnaDoc, { hasBody: undefined })], [10, 13, 12, 11]],
    ['only another document’s card line', [qnaCardLine(OTHER_LINE_DOC)], [20, 10, 13, 12, 11]],
    ['no card line', [], [10, 13, 12, 11]],
  ])('keeps the question line open for %s', async (_label, lines, ids) => {
    const { wrapper } = await qnaMountTab(qnaTarget({ cardDocuments: lines }))
    expect(qnaIds(wrapper)).toEqual(ids)
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(true)
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(false)
  })

  it.each([
    ['the document read not back', () => void server.holdNext('document')],
    ['the document read failed', () => server.failReads('document', serverError())],
    [
      'the AI activity read failed and the document read says superseded',
      () => {
        server.failReads('activity', serverError())
        server.supersededBy = SUPERSEDING_DOC
      },
    ],
  ])('keeps the question line open when %s', async (_label, arrange) => {
    arrange()
    const { wrapper } = await qnaMountTab(qnaTarget())
    expect(qnaIds(wrapper)).toEqual([10, 13, 12, 11])
    expect(wrapper.find('[data-test="qna-ask"]').exists()).toBe(true)
    expect(qnaIsDisabled(qnaAskInput(wrapper))).toBe(false)
  })
})
