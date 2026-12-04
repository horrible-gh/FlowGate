import { ConversationRequestError } from './api'
import type { AiRunState } from './types'

export type RunMembershipField = 'runId' | 'docRef' | 'actionScope' | 'groupId'
export type RunRestoreFailure =
  | { runId: string; reason: 'membership_mismatch'; fields: RunMembershipField[] }
  | { runId: string; reason: 'http_error'; status: number }
  | { runId: string; reason: 'request_error'; kind: 'no_response' | 'type_error' | 'error' | 'unknown' }

/** Diagnostic only: runBelongsToChat remains the authority for accepting a run. */
export function runMembershipFailure(run: AiRunState, runId: string, chatId: string, listedLiveChatId: string | null = null): RunRestoreFailure {
  const fields: RunMembershipField[] = []
  const docRef = run.docRef ?? (run.status === 'running' ? listedLiveChatId : null)
  if (run.runId !== runId) fields.push('runId')
  if (docRef !== chatId) fields.push('docRef')
  if (run.actionScope != null && run.actionScope !== 'chat') fields.push('actionScope')
  if (run.groupId != null && run.groupId !== chatId.split('.').slice(0, 3).join('.')) fields.push('groupId')
  return { runId, reason: 'membership_mismatch', fields }
}

/** Never log exception messages, server codes, response bodies, URLs or headers. */
export function runLookupFailure(runId: string, error: unknown): RunRestoreFailure {
  if (error instanceof ConversationRequestError) {
    if (error.status != null && Number.isInteger(error.status) && error.status >= 100 && error.status <= 599) {
      return { runId, reason: 'http_error', status: error.status }
    }
    return { runId, reason: 'request_error', kind: 'no_response' }
  }
  return { runId, reason: 'request_error', kind: error instanceof TypeError ? 'type_error' : error instanceof Error ? 'error' : 'unknown' }
}
