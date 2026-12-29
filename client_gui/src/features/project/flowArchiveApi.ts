// Display-only archive. Kept separate from Git archive/restore APIs.
import type { AxiosRequestConfig } from 'axios'
import { getRequest, postRequest } from '@shared/api'
import { SUPPRESS_FORBIDDEN_FLAG } from '@shared/permissions/forbidden'
import { toGraphError } from './flowGraphApi'

export interface FlowArchiveState {
  archived: boolean
  archivedAt: string | null
  archivedBy: string | null
  eligible: boolean
  /** false = the Flow is not completed (archiving it asks once). Absent in the response = false. */
  completed: boolean
  reason: string | null
}

function state(raw: any): FlowArchiveState {
  if (raw?.ok !== true || typeof raw.archived !== 'boolean' || typeof raw.eligible !== 'boolean') {
    throw new Error('Invalid flow archive response')
  }
  return { archived: raw.archived, archivedAt: raw.archived_at ?? null, archivedBy: raw.archived_by ?? null,
    eligible: raw.eligible, completed: raw.completed === true, reason: raw.reason ?? null }
}

/** `ownRefusal`: the caller shows a refusal (403) itself, so the common "no permission" box is not raised. */
export async function readFlowArchive(flowId: string, options: { ownRefusal?: boolean } = {}): Promise<FlowArchiveState> {
  const config = (options.ownRefusal ? { [SUPPRESS_FORBIDDEN_FLAG]: true } : {}) as AxiosRequestConfig
  try {
    return state((await getRequest(`/api/v1/flows/${encodeURIComponent(flowId)}/archive`, {}, config)).data)
  } catch (error) { throw toGraphError(error, '') }
}

export async function changeFlowArchive(flowId: string, archived: boolean): Promise<FlowArchiveState> {
  try {
    return state((await postRequest(`/api/v1/flows/${encodeURIComponent(flowId)}/${archived ? 'archive' : 'restore'}`, {})).data)
  } catch (error) { throw toGraphError(error, '') }
}
