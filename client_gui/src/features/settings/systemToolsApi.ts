// System › Tool installation: Git, Node.js and the AI CLIs FlowGate installs on its own server (administrators only).
//
//   state of every tool   GET    /system/tools
//   start an install      POST   /system/tools/installs   {tools, reinstall}
//   follow / cancel it    GET | DELETE /system/tools/installs/{id}
//   delete a tool         DELETE /system/tools/{tool}
//   log Claude or Codex in  POST /system/tools/logins   {tool}
//   follow / cancel it    GET | DELETE /system/tools/logins/{id}
//   the code Claude asks for  POST /system/tools/logins/{id}/code   {code}
//
// A refusal answers {"ok": false, "error": "<code>"}; the screen words the code (gui.settings.tools.errors).

import { deleteRequest, getRequest, postRequest } from '@shared/api'
import { isRecord, normalizeApiError } from '@shared/apiErrors'
import type { ProviderItem } from '@/features/ai'

const API = '/api/v1/system/tools'

export const TOOLS_POLL_MS = 1000

// Both follow reads run on a timer: as background reads they do not make the app read the permissions again each time.
const FOLLOW = { background: true }

export type ToolName = 'git' | 'node' | 'claude' | 'codex' | 'gemini'
/** The tools FlowGate can log in. */
export type LoginTool = Extract<ToolName, 'claude' | 'codex'>
export type ToolState = 'missing' | 'failed' | 'installed' | 'system' | 'manual'
export type ToolStage = 'waiting' | 'download' | 'verify' | 'extract' | 'install' | 'test' | 'done'

export type ToolProvider = Pick<ProviderItem, 'id' | 'name' | 'kind' | 'exec_type' | 'cli_command'>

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
  /** Claude and Codex only: the AI provider that runs the tool. */
  provider?: ToolProvider | null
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

export interface ToolLoginView {
  id: string
  tool: LoginTool
  /** `waiting` = for the person, `checking` = a code was sent. */
  state: 'starting' | 'waiting' | 'checking' | 'done' | 'failed' | 'cancelled'
  url: string | null
  /** Codex only: the code to enter on the page. */
  user_code: string | null
  /** Why it failed, or `code_incomplete` while it waits for the code again. */
  error: string | null
  /** The last output of a login that failed. */
  detail: string | null
}

export const fetchTools = async (): Promise<ToolsView> => (await getRequest<ToolsView>(API)).data

export const startToolInstall = async (tool: ToolName, reinstall = false): Promise<ToolInstall> =>
  (await postRequest<ToolInstall>(`${API}/installs`, { tools: [tool], reinstall })).data

export const fetchToolInstall = async (id: string): Promise<ToolInstall> =>
  (await getRequest<ToolInstall>(`${API}/installs/${encodeURIComponent(id)}`, {}, FOLLOW)).data

export const cancelToolInstall = async (id: string): Promise<ToolInstall> =>
  (await deleteRequest<ToolInstall>(`${API}/installs/${encodeURIComponent(id)}`)).data

export async function removeTool(tool: ToolName): Promise<void> {
  await deleteRequest(`${API}/${tool}`)
}

export const postToolLogin = async (tool: LoginTool): Promise<ToolLoginView> =>
  (await postRequest<ToolLoginView>(`${API}/logins`, { tool })).data

export const fetchToolLogin = async (id: string): Promise<ToolLoginView> =>
  (await getRequest<ToolLoginView>(`${API}/logins/${encodeURIComponent(id)}`, {}, FOLLOW)).data

export const postToolLoginCode = async (id: string, code: string): Promise<ToolLoginView> =>
  (await postRequest<ToolLoginView>(`${API}/logins/${encodeURIComponent(id)}/code`, { code })).data

/** The login can have ended before: the answer says how it stands. */
export const cancelToolLogin = async (id: string): Promise<ToolLoginView> =>
  (await deleteRequest<ToolLoginView>(`${API}/logins/${encodeURIComponent(id)}`)).data

/** The code of a failed request: the server's own, `network` without an answer, else `failed`. */
export function toolsErrorCode(error: unknown): string {
  if (normalizeApiError(error).network) return 'network'
  const response = isRecord(error) ? error.response : null
  const body = isRecord(response) ? response.data : null
  return isRecord(body) && typeof body.error === 'string' ? body.error : 'failed'
}
