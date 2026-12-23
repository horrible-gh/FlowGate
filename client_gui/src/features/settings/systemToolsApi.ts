// System › Tool installation: Git, Node.js and the AI CLIs FlowGate installs on its own server (administrators only).
//
//   state of every tool   GET    /system/tools
//   start an install      POST   /system/tools/installs   {tools, reinstall}
//   follow / cancel it    GET | DELETE /system/tools/installs/{id}
//   delete a tool         DELETE /system/tools/{tool}
//
// A refusal answers {"ok": false, "error": "<code>"}; the screen words the code (gui.settings.tools.errors).

import { deleteRequest, getRequest, postRequest } from '@shared/api'
import { isRecord, normalizeApiError } from '@shared/apiErrors'
import type { ProviderItem } from '@/features/ai'

const API = '/api/v1/system/tools'

export const TOOLS_POLL_MS = 1000

export type ToolName = 'git' | 'node' | 'claude' | 'codex' | 'gemini'
export type ToolState = 'missing' | 'failed' | 'installed' | 'system' | 'manual'
export type ToolStage = 'waiting' | 'download' | 'verify' | 'extract' | 'install' | 'test' | 'done'

export interface ToolRow {
  tool: ToolName
  /** `installed` = by FlowGate, `system` = already on the computer, `manual` = FlowGate cannot install it. */
  state: ToolState
  version: string | null
  path: string | null
  can_install: boolean
  can_remove: boolean
  /** Set only when FlowGate knows a newer version than the installed one. */
  update_version: string | null
  skipped: boolean
  /** Code of the last failure; an installed tool keeps it after a failed reinstall. */
  error: string | null
  manual_command: string | null
  login_command: string | null
  /** Claude and Codex only: the AI provider that runs the tool. */
  provider?: Pick<ProviderItem, 'id' | 'name' | 'kind' | 'exec_type' | 'cli_command'> | null
}

export interface ToolInstallItem {
  tool: ToolName
  stage: ToolStage
  state: 'waiting' | 'running' | 'done' | 'failed' | 'cancelled'
  received: number | null
  total: number | null
  error: string | null
  log_tail: string[]
}

export interface ToolInstall {
  id: string
  state: 'running' | 'done' | 'failed' | 'cancelled'
  cancellable: boolean
  items: ToolInstallItem[]
}

export interface ToolsView {
  in_container: boolean
  /** The running or last install. */
  install: ToolInstall | null
  tools: ToolRow[]
  startup_errors: string[]
}

export const fetchTools = async (): Promise<ToolsView> => (await getRequest<ToolsView>(API)).data

export const startToolInstall = async (tool: ToolName, reinstall = false): Promise<ToolInstall> =>
  (await postRequest<ToolInstall>(`${API}/installs`, { tools: [tool], reinstall })).data

export const fetchToolInstall = async (id: string): Promise<ToolInstall> =>
  (await getRequest<ToolInstall>(`${API}/installs/${encodeURIComponent(id)}`)).data

export const cancelToolInstall = async (id: string): Promise<ToolInstall> =>
  (await deleteRequest<ToolInstall>(`${API}/installs/${encodeURIComponent(id)}`)).data

export async function removeTool(tool: ToolName): Promise<void> {
  await deleteRequest(`${API}/${tool}`)
}

/** The code of a failed request: the server's own, `network` without an answer, else `failed`. */
export function toolsErrorCode(error: unknown): string {
  if (normalizeApiError(error).network) return 'network'
  const response = isRecord(error) ? error.response : null
  const body = isRecord(response) ? response.data : null
  return isRecord(body) && typeof body.error === 'string' ? body.error : 'failed'
}
