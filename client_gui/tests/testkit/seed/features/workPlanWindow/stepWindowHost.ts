// Serves a work plan and its pre-instruction uploads to the work plan edit window and its Step windows, and drives them.
import { reactive } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { WorkPlanEditWindows } from '@/features/workPlanWindow'
import { workPlanStepWindowList } from '@/features/workPlanWindow/workPlanStepEditWindows'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { fileDrag } from '@testkit/browser/fileDrag'
import {
  ACTIVE_PATH, PLAN_DOC, READ_ROUTE, SAVE_ROUTE, WP_PATH, click, documentChanged, open, q, row, serveDeployStatus, type SavedPlan,
} from '@testkit/seed/features/workPlanWindow/planEditHost'
import { planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { settle } from '@testkit/time/settle'

export const UPLOAD_PATH = `${WP_PATH}/pre-instruction-attachments`
export const UPLOAD_ROUTE = 'POST /api/v1/documents/:doc/work-plan/pre-instruction-attachments'

export type StepLock = 'read_only' | 'run_locked' | null

export interface StepServer {
  /** The plan read answer; change it to change what the next read says. */
  answer: Record<string, any>
  /** The Flow's AI run as `GET /api/v1/ai-invoke/active` answers it. */
  activity: Record<string, unknown>
  /** The window lock the host reports to the edit window (reactive). */
  lock: { value: StepLock }
  /** The reserved attachment files the server holds: uploaded, and not yet cleaned up by a successful save. */
  reserved: Set<string>
  /** The plan body as the last accepted save stored it (new cards named). */
  saved(): Record<string, any>
  failNextSave(reply: Reply): void
  failNextUpload(reply: Reply): void
  /** The next upload waits until `release` is called with its answer. */
  holdNextUpload(): Hold
  saves(): SavedPlan[]
  uploads(): RecordedRequest[]
  /** The multipart fields of the upload with the given index. */
  uploadForm(index?: number): { file: File; step_key: string }
}

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

/** The attachment reference the server gives for an uploaded file name. */
export const refFile = (name = 'new.txt') => ({ doc_id: PLAN_DOC, filename: `__wp_pre_instruction__T-1__${name}`, original_filename: name, content_sha256: 'b'.repeat(64) })

/** Register the plan read, the save, the deploy status, the upload and the Flow's AI run routes. */
export function serveSteps(): StepServer {
  let saved: Record<string, any> | null = null
  const server: StepServer = {
    answer: planReadAnswer(),
    activity: { active: false },
    lock: reactive({ value: null as StepLock }),
    reserved: new Set<string>(),
    saved: () => saved!,
    failNextSave: (reply) => void apiFake.on(SAVE_ROUTE, reply, saveReply),
    failNextUpload: (reply) => void apiFake.on(UPLOAD_ROUTE, reply, uploadReply),
    holdNextUpload() {
      const held = apiFake.hold()
      apiFake.on(UPLOAD_ROUTE, held.reply, uploadReply)
      return held
    },
    saves: () => apiFake.requests.filter((request) => request.method === 'PUT' && request.path === WP_PATH).map((request) => request.body as SavedPlan),
    uploads: () => apiFake.requests.filter((request) => request.path === UPLOAD_PATH),
    uploadForm: (index = 0) => server.uploads()[index].body as { file: File; step_key: string },
  }
  const saveReply = (request: RecordedRequest): Reply => {
    const payload = request.body as SavedPlan
    const body = clone(payload.body)
    for (const step of body.steps) if (!step.card_id) step.card_id = `new_${step.pair_role === 'result' ? step.pair_key : step.key}`
    const used = new Set(body.steps.map((step: any) => step.pre_instruction_attachment?.filename))
    for (const name of server.reserved) if (!used.has(name)) server.reserved.delete(name)
    saved = body
    server.answer = { ...server.answer, body, revision_no: payload.base_revision_no + 1 }
    return apiFake.ok({ ok: true, ...clone(server.answer) })
  }
  const uploadReply = (request: RecordedRequest): Reply => {
    const reference = refFile(((request.body as { file: File }).file).name)
    server.reserved.add(reference.filename)
    return apiFake.ok({ ok: true, reference })
  }
  apiFake.on(READ_ROUTE, () => apiFake.ok(clone(server.answer)))
  apiFake.on(`GET ${ACTIVE_PATH}`, () => apiFake.ok(server.activity))
  apiFake.on(SAVE_ROUTE, saveReply)
  apiFake.on(UPLOAD_ROUTE, uploadReply)
  serveDeployStatus()
  return server
}

/** Mount the host of the work plan edit windows. */
export async function mountEditWindows(): Promise<VueWrapper> {
  return (await mountApp(WorkPlanEditWindows)).wrapper
}

export const win = (index = 0) => workPlanStepWindowList()[index]
export const child = (index = 0) => document.body.querySelector<HTMLElement>(`[data-test="wp-step-window"][data-window="${win(index).id}"]`)!
export const disabled = (node: HTMLElement | null) => (node as HTMLButtonElement).disabled
export const inputValue = (node: HTMLElement | null) => (node as HTMLInputElement).value
export const card = (cardId: string) => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-card"][data-card="${cardId}"]`)!
export const quantity = (type = 'T') => document.body.querySelector<HTMLElement>(`[data-test="wp-edit-quantity"][data-type="${type}"]`)!

/** Set the value of an input or text area and tell the window. */
export async function fill(node: HTMLElement | null, value: string): Promise<void> {
  if (!(node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement)) throw new Error('no input')
  node.value = value
  node.dispatchEvent(new Event('input', { bubbles: true }))
  await settle(2)
}

/** Answer the open confirmation dialog: the confirm button, or the cancel button when `yes` is false. */
export async function confirm(yes = true): Promise<void> {
  const buttons = document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')
  await click(buttons[yes ? 1 : 0])
}

export async function pencil(rowId: string): Promise<void> {
  await click(q('wp-edit-step-edit', row(rowId)!))
}

/** Open the plan window (locked as the server's lock says) and the Step window of the row. */
export async function openStep(server: StepServer, rowId = 'c_t1|main'): Promise<void> {
  await open({ external: () => server.lock.value })
  await pencil(rowId)
}

export const refresh = () => documentChanged(PLAN_DOC)

/** Choose a file of the given size in the Step window's file input. */
export async function chooseFile(name = 'new.txt', size = 2): Promise<void> {
  const input = q('wp-step-file', child())!
  Object.defineProperty(input, 'files', { configurable: true, value: [new File(['x'.repeat(size)], name)] })
  input.dispatchEvent(new Event('change', { bubbles: true }))
  await settle(2)
}

export const bytes = (name: string, size = 2) => new File(['x'.repeat(size)], name)

/** Drag files over the Step window's drop area and drop them. */
export async function drop(files: File[], types: string[] = files.length ? ['Files'] : ['text/plain']) {
  const zone = q('wp-step-drop', child())!
  const drag = fileDrag(zone)
  const over = drag.dragover(files, types)
  await settle(2)
  const dragging = zone.classList.contains('is-drag-over')
  const dropped = drag.drop(files, types)
  await settle(2)
  return { over: over.event, effect: over.transfer.dropEffect, event: dropped.event, dragging }
}
