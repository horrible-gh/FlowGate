// The Q&A windows on screen: the window group mounted alone, readers of what a window shows (windows are drawn in the page body), and the clean start.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import QnaWindows from '@/features/qna/QnaWindows.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { mountApp } from '@testkit/mount/mountApp'
import type { qnaServer } from '@testkit/seed/features/qna/qnaServer'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

export interface qnaWindowsScreenShape {
  wrapper: VueWrapper
  /** The server side of the project event stream (already open). */
  frames: ProjectEventFrames
}

/** The open-window records the host would hand over for these questions. */
export const qnaWindowList = (itemIds: number[]) => itemIds.map((itemId) => ({ id: String(itemId), itemId, x: 160, y: 140 }))

/** Mount the windows of the given questions on a target and wait until their reads are answered. */
export async function qnaMountWindows(target: InspectorTarget, itemIds: number[], locale?: 'ko' | 'en' | 'ja'): Promise<qnaWindowsScreenShape> {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(QnaWindows, { props: { target, windows: qnaWindowList(itemIds) }, locale })
  frames.open()
  await settle(3)
  return { wrapper, frames }
}

// --- What a window shows ---------------------------------------------------------------------------------------

export const qnaWindowOf = (itemId: number): HTMLElement | null => document.body.querySelector<HTMLElement>(`[data-test="qna-window"][data-item="${itemId}"]`)
export const qnaWindowText = (itemId: number, test: string): string | null => qnaWindowOf(itemId)?.querySelector(`[data-test="${test}"]`)?.textContent ?? null
export const qnaWindowHas = (itemId: number, test: string): boolean => (qnaWindowOf(itemId)?.querySelector(`[data-test="${test}"]`) ?? null) !== null
export const qnaWindowIds = (): string[] => [...document.body.querySelectorAll('[data-test="qna-window"]')].map((win) => win.getAttribute('data-item') ?? '')
export const qnaInWindow = (itemId: number, selector: string) => new DOMWrapper(qnaWindowOf(itemId) ?? document.createElement('div')).find(selector)
export const qnaSubmitOf = (itemId: number) => qnaInWindow(itemId, '[data-test="qna-window-submit"]')
export const qnaFieldOf = (itemId: number): HTMLTextAreaElement => qnaWindowOf(itemId)!.querySelector<HTMLTextAreaElement>('textarea[data-test="qna-window-body-input"]')!
export const qnaOptionsOf = (itemId: number) => new DOMWrapper(qnaWindowOf(itemId) ?? document.createElement('div')).findAll('[data-test="qna-window-option"]')
export const qnaIsDisabled = (el: { attributes(name: string): string | undefined }): boolean => el.attributes('disabled') !== undefined
/** The mode badge of the window title line (the read-only mark). */
export const qnaModeBadge = (): HTMLElement | null => document.body.querySelector<HTMLElement>('[data-test="qna-window-mode"]')

export async function qnaWrite(itemId: number, text: string): Promise<void> {
  await qnaInWindow(itemId, 'textarea[data-test="qna-window-body-input"]').setValue(text)
}

/** Press the window's send button and wait until the server answered and the reads after it are back. */
export async function qnaSend(itemId: number): Promise<void> {
  await qnaSubmitOf(itemId).trigger('click')
  await settle(3)
}

/** Press the window's own × (its close button). */
export async function qnaCloseWindow(itemId: number): Promise<void> {
  qnaWindowOf(itemId)!.closest('.ui-modeless-panel')!.querySelector<HTMLButtonElement>('[data-modeless-action="close"]')!.click()
  await settle(2)
}

// --- The AI line -------------------------------------------------------------------------------------------------

export const qnaAiButton = (itemId: number) => qnaInWindow(itemId, '[data-test="qna-window-ai-request"]')
export const qnaAiPicker = (itemId: number) => qnaInWindow(itemId, 'select[data-test="qna-window-ai-provider"]')
export const qnaAiFailure = (itemId: number) => qnaInWindow(itemId, '[data-test="qna-window-ai-failure"]')
export const qnaAiWaiting = (itemId: number) => qnaInWindow(itemId, '[data-test="qna-window-ai-waiting"]')

export async function qnaRequestAi(itemId: number): Promise<void> {
  await qnaAiButton(itemId).trigger('click')
  await settle(3)
}

/** A refusal icon: its role, focus, accessible name, tooltip and the text it draws. */
export function qnaIconView(el: { attributes(name: string): string | undefined; text(): string }) {
  return { role: el.attributes('role'), focusable: el.attributes('tabindex'), name: el.attributes('aria-label'), description: el.attributes('title'), text: el.text() }
}

// --- Server frames -----------------------------------------------------------------------------------------------

/** One server frame, let through the coalescing window, and the reads it causes answered. */
export async function qnaReceive(frames: ProjectEventFrames, clock: FakeClock, type: string, fields: Parameters<ProjectEventFrames['emit']>[1] = {}): Promise<void> {
  frames.emit(type, fields)
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle(3)
}

/** The AI run answers; the server tells the screen (`qna_answer_registered`, then the end of the run). */
export async function qnaAiAnswerArrives(
  server: ReturnType<typeof qnaServer>,
  frames: ProjectEventFrames,
  clock: FakeClock,
  docId: string,
  body?: string,
): Promise<void> {
  server.aiAnswers(body)
  frames.emit('qna_answer_registered', { docId, payload: { doc_id: docId } })
  frames.emit('ai_invoke_finished', { groupId: docId.split('.').slice(0, 3).join('.'), docId })
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle(3)
}
