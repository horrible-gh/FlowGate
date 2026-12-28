import { afterEach, beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { defineComponent, h } from 'vue'
import { receiveFlowOpens, type FlowOpenRequest } from '@/core/overlay/flowOpenPort'
import QnaWindowHost from '@/features/qna/QnaWindowHost.vue'
import { openQnaWindow } from '@/features/qna/useQnaWindows'
import { pointerFake } from '@testkit/browser/pointerFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, serverError } from '@testkit/network/httpErrors'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { qnaFlow, qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { qnaTarget } from '@testkit/seed/features/qna/qnaTargets'
import { qnaCloseWindow, qnaFieldOf, qnaInWindow, qnaOptionsOf, qnaWindowHas, qnaWindowText, qnaWrite } from '@testkit/seed/features/qna/qnaWindowScreen'
import { settle } from '@testkit/time/settle'

const ARCHIVE = 'GET /api/v1/flows/:id/archive'
const NAMES = { flowName: '로그폴더 지정 불가', projectName: 'FileForge' }

/** The app: its own window host while the Designer is away, the Designer's while it is there. */
const Screen = defineComponent({
  props: { designer: Boolean },
  setup: (props) => () => [h(QnaWindowHost, { fallback: true }), props.designer ? h(QnaWindowHost, { target: qnaTarget() }) : null],
})

async function openWindow(locale: 'ko' | 'en' | 'ja' = 'ko', names: typeof NAMES | null = NAMES) {
  projectEventFrames()
  const { wrapper } = await mountApp(Screen, { props: { designer: false }, locale })
  openQnaWindow(qnaTarget(), 10, null, names)
  await settle(3)
  return wrapper
}

const openFlow = async () => {
  await qnaInWindow(10, '[data-test="qna-window-open-flow"]').trigger('click')
  await settle(2)
}

beforeEach(() => { qnaServer() })
afterEach(() => pointerFake('mouse'))

describe('the Flow line of a question window', () => {
  it.each([['ko', '플로우 열기'], ['en', 'Open Flow'], ['ja', 'フローを開く']] as const)('names the project and the Flow over the document in %s', async (locale, name) => {
    await openWindow(locale)
    expect(qnaWindowText(10, 'qna-window-flow-name')).toBe('FileForge · F48(로그폴더 지정 불가)')
    expect(qnaWindowText(10, 'qna-window-open-flow')).toBe(name)
    const line = qnaInWindow(10, '[data-test="qna-window-flow"]').element
    const doc = qnaInWindow(10, '[data-test="qna-window-doc"]').element
    expect(line.compareDocumentPosition(doc) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('shows the ids while the names are not known', async () => {
    await openWindow('ko', null)
    expect(qnaWindowText(10, 'qna-window-flow-name')).toBe(`${qnaTarget().projectId} · ${qnaFlow}`)
  })

  it('has the names and no button on a phone', async () => {
    viewportSize(390, 844)
    pointerFake('touch')
    await openWindow()
    expect(qnaWindowText(10, 'qna-window-flow-name')).toBe('FileForge · F48(로그폴더 지정 불가)')
    expect(qnaWindowHas(10, 'qna-window-open-flow')).toBe(false)
  })

  it('opens the Flow and keeps the window, its names and the answer being written when the Designer takes the windows over and gives them back', async () => {
    const opened: FlowOpenRequest[] = []
    onTestFinished(receiveFlowOpens((request) => { opened.push(request) }))
    apiFake.on(ARCHIVE, apiFake.ok({ ok: true, archived: false, eligible: false }))
    const wrapper = await openWindow()
    await qnaWrite(10, '쓰던 답변')
    await qnaOptionsOf(10)[1]!.trigger('click')
    await openFlow()
    expect(opened).toEqual([{ projectId: qnaTarget().projectId, flowId: qnaFlow, flowName: NAMES.flowName }])

    for (const designer of [true, false]) {
      await wrapper.setProps({ designer })
      await settle(3)
      expect(document.body.querySelectorAll('[data-test="qna-window"]')).toHaveLength(1)
      expect(qnaFieldOf(10).value).toBe('쓰던 답변')
      expect(qnaOptionsOf(10)[1]!.attributes('aria-pressed')).toBe('true')
      expect(qnaWindowText(10, 'qna-window-flow-name')).toBe('FileForge · F48(로그폴더 지정 불가)')
    }
  })

  it('forgets the answer being written when its window is closed', async () => {
    await openWindow()
    await qnaWrite(10, '쓰던 답변')
    await qnaCloseWindow(10)
    openQnaWindow(qnaTarget(), 10, null, NAMES)
    await settle(3)
    expect(qnaFieldOf(10).value).toBe('')
  })

  it.each([
    ['deleted', httpError(404, { ok: false, error: { code: 'flow_not_found', message: 'm' } }), '삭제된 플로우라 열 수 없습니다.'],
    ['not permitted', httpError(403, { ok: false, error: { code: 'flow_access_denied', message: 'm' } }), '이 플로우를 볼 권한이 없어 열 수 없습니다.'],
    ['not answered for', serverError(), '플로우를 열지 못했습니다. 다시 시도해 주세요.'],
  ])('says in the window why a Flow that is %s does not open', async (_name, reply, text) => {
    const opened: FlowOpenRequest[] = []
    onTestFinished(receiveFlowOpens((request) => { opened.push(request) }))
    apiFake.on(ARCHIVE, reply)
    await openWindow()
    await qnaWrite(10, '쓰던 답변')
    await openFlow()
    expect(qnaWindowText(10, 'qna-window-open-flow-failure')).toBe(text)
    expect(opened).toEqual([])
    expect(qnaFieldOf(10).value).toBe('쓰던 답변')
  })
})
