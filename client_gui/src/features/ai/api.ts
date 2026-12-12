// AI API adapter. Reuses `@shared/api` transport.
// AI evaluation and AI groups belong to no project (the earlier change the discussion ); only the
// connection test still runs under a project.

import { deleteRequest, getRequest, patchRequest, postRequest, putRequest } from '@shared/api'
import { isRecord, normalizeApiError } from '@shared/apiErrors'
import i18n from '@shared/i18n'
import { serverDetailOf } from '../../core/i18n/serverDetail'
import { PROVIDERS_MAX } from './limits'
import { FIELD_MAX } from './providers/providerValidation'
import type {
  AiConnectionTest,
  AiConnectionTestCurrent,
  AiEvaluation,
  AiEvaluationBatchResult,
  AiEvaluationGroupsResponse,
  AiEvaluationHistoryResponse,
  AiEvaluationSet,
  AiEvaluationSetInput,
  AiGroup,
  AiRoleProfiles,
  AiRoleProfileOptions,
  RoleProfileRole,
  RoleProfileValue,
  TargetLimitMin,
  AiGroupCreateInput,
  AiGroupRoleInput,
  AiGroupStateInput,
  AiGroupUpdateInput,
  AiProbeResult,
  CliModelCatalog,
  CliPresetComposeInput,
  CliPresetComposeResult,
  CliPresetParseResult,
  MyAiPreferences,
  MyAiPreferencesUpdate,
  ProviderItem,
  SystemAiSettings,
  UserAiOrder,
  UserAiSettings,
  VisibleSystemAi,
} from './types'

import { AI_ROLES, type AiRoleValues, type MyAiRoles } from './roles/types'
import { toMyAiRoles, aiRolePayload } from './roles/roleValues'

const project = (projectId: string) => `/api/v1/projects/${encodeURIComponent(projectId)}`
const API = '/api/v1'

/** One rejected field of a 422 validation failure ({field, reason, index?, max?}). */
export interface AiFieldError {
  field: string
  reason: string
  index?: number
  max?: number
}

/** A failed AI request: the localized message plus the server code and per-field reasons, so a
 *  form can point at the field that was rejected. */
export class AiRequestError extends Error {
  constructor(message: string, readonly code: string | null, readonly fieldErrors: AiFieldError[]) {
    super(message)
    this.name = 'AiRequestError'
  }
}

function fieldErrorsOf(source: Readonly<Record<string, unknown>>): AiFieldError[] {
  const raw = source.errors
  if (!Array.isArray(raw)) return []
  return raw.flatMap((entry) => {
    if (!entry || typeof entry !== 'object') return []
    const { field, reason, index, max } = entry as Record<string, unknown>
    if (typeof field !== 'string' || typeof reason !== 'string') return []
    return [{
      field,
      reason,
      ...(typeof index === 'number' ? { index } : {}),
      ...(typeof max === 'number' ? { max } : {}),
    }]
  })
}

// A flat body ({"code": ...}) carries its code at the top level; only a code with a dictionary entry counts.
function flatCodeOf(error: unknown): string | null {
  const response = isRecord(error) ? error.response : null
  const body = isRecord(response) ? response.data : null
  const code = isRecord(body) && typeof body.code === 'string' ? body.code.trim() : ''
  return code && i18n.global.te(`gui.ai.errors.${code}`) ? code : null
}

// The AI routes answer {"error": {"code"}}; show the localized reason for a known code
// (gui.ai.errors.<code>) instead of one generic "failed" line, and keep an unknown code visible.
// every call names its operation's localized fallback by key, used for a
// network failure, an empty body or an unknown code without the server's own words; the server's
// own diagnostic is kept as it came, and an axios transport line never stands in for it.
function aiErrorMessage(error: unknown, fallbackKey: string, fieldErrors: AiFieldError[], providers: ProviderItem[]): string {
  const { code: nestedCode, network, status } = normalizeApiError(error)
  const code = nestedCode ?? flatCodeOf(error)
  if (network) return String(i18n.global.t('error.network'))
  if (status === 401) return String(i18n.global.t('error.unauthorized'))
  // An AI group refusal names its reason (e.g. ai_group_edit_forbidden); any other 403 stays generic.
  if (status === 403 && code && i18n.global.te(`gui.ai.errors.${code}`)) return String(i18n.global.t(`gui.ai.errors.${code}`))
  if (status === 403) return String(i18n.global.t('error.forbidden'))
  if (code === 'provider_in_use') return String(i18n.global.t('common.toast.ai_provider_in_use'))
  // the first AI setup was refused because cards of the Flow run - name them.
  if (code === 'ai_role_setup_cards_running') {
    const params = normalizeApiError(error).source.params as { cards?: unknown } | undefined
    const list = params?.cards
    const cards = (Array.isArray(list) ? list : [])
      .map((card) => (card && typeof card === 'object' ? (card as Record<string, unknown>) : {}))
      .map((card) => String(card.label ?? card.node_key ?? ''))
      .filter(Boolean)
      .join(', ')
    return String(i18n.global.t('gui.ai.errors.ai_role_setup_cards_running', { cards }))
  }
  if (fieldErrors.length) {
    return fieldErrors.map((error) => {
      const fieldKey = `settings.ai.field.${error.field}`
      const reasonKey = `settings.ai.reason.${error.reason}`
      const field = i18n.global.te(fieldKey) ? i18n.global.t(fieldKey) : error.field
      const reason = i18n.global.te(reasonKey) ? i18n.global.t(reasonKey, {
        max: error.max ?? FIELD_MAX[error.field] ?? PROVIDERS_MAX,
      }) : error.reason
      if (error.index !== undefined) {
        const name = providers[error.index]?.name || ''
        return String(i18n.global.t(name ? 'settings.ai.saveerr_row' : 'settings.ai.saveerr_row_noname', {
          row: error.index + 1, name, field, reason,
        }))
      }
      return String(i18n.global.t('settings.ai.saveerr_field', { field, reason }))
    }).join('\n')
  }
  const fallback = () => String(i18n.global.t(fallbackKey))
  if (!network && code) {
    const key = `gui.ai.errors.${code}`
    if (i18n.global.te(key)) return String(i18n.global.t(key))
    return `${serverDetailOf(error) || fallback()} (${code})`
  }
  return serverDetailOf(error) || fallback()
}

async function call<T>(request: () => Promise<{ data: T }>, fallbackKey: string, providers: ProviderItem[] = []): Promise<T> {
  try {
    return (await request()).data
  } catch (error) {
    const { code, source } = normalizeApiError(error)
    const fieldErrors = fieldErrorsOf(source)
    throw new AiRequestError(aiErrorMessage(error, fallbackKey, fieldErrors, providers), code ?? flatCodeOf(error), fieldErrors)
  }
}

export interface SequenceStep {
  item_seq: number
  type?: string | null
  status?: string | null
}

export async function listSequenceSteps(docRef: string): Promise<SequenceStep[]> {
  const data = await call(
    () => getRequest<{ items?: SequenceStep[] }>('/api/v1/workflow/sequence', { doc_id: docRef }),
    'gui.ai.request_failed.sequence_load',
  )
  return data.items ?? []
}

// ── Owned AI lists: "시스템 AI" (administrator) / "내 AI" (the signed-in user) ────────

export async function fetchSystemAi(): Promise<SystemAiSettings> {
  return call(() => getRequest<SystemAiSettings>('/api/v1/system/ai-settings'), 'gui.ai.request_failed.system_load')
}

// target_agent_id belongs to remote CLI and remote API (F130) only; every other connection is
// sent without the field.
export function toWireProviders(providers: ProviderItem[]): ProviderItem[] {
  return providers.map((provider) => {
    if (provider.exec_location === 'remote') return provider
    const { target_agent_id: _dropped, ...rest } = provider
    return rest
  })
}

export async function saveSystemAi(providers: ProviderItem[], defaultProviderId: string | null): Promise<SystemAiSettings> {
  const wire = toWireProviders(providers)
  return call(
    () => putRequest<SystemAiSettings>('/api/v1/system/ai-settings', { providers: wire, default_provider_id: defaultProviderId }),
    'gui.ai.request_failed.system_save', wire,
  )
}

// F155: a remote CLI probe waits up to 120s on the server for its Agent's answer.
const remoteCliProbeConfig = (provider: ProviderItem) =>
  provider.exec_type === 'cli' && provider.exec_location === 'remote' ? { timeout: 130_000 } : undefined

export async function probeSystemAi(provider: ProviderItem): Promise<AiProbeResult> {
  return call(
    () => postRequest<AiProbeResult>('/api/v1/system/ai-settings/test-provider', {
      exec_type: provider.exec_type,
      kind: provider.kind,
      cli_command: provider.cli_command ?? null,
      api_base_url: provider.api_base_url ?? null,
      // F130: an API row is tested from its saved settings and key on the server.
      // F155: a remote CLI row is run once on its Agent from its saved settings.
      ...((provider.exec_type === 'api' || provider.exec_location === 'remote') && provider.id
        ? { provider_id: provider.id } : {}),
      // The server runs a remote row only while its saved connection is still a remote CLI.
      ...(provider.exec_location === 'remote' ? { exec_location: 'remote' } : {}),
    }, remoteCliProbeConfig(provider)),
    String(i18n.global.t('gui.ai.providers.test_start_failed')),
  )
}

// F130: 실행 확인 of one of my own saved API connections (its saved settings and key on the server).
export async function probeMyAi(provider: ProviderItem): Promise<AiProbeResult> {
  return call(
    // F155: the row this screen shows; the server runs nothing if the saved connection changed since.
    () => postRequest<AiProbeResult>(`/api/v1/me/ai-providers/${encodeURIComponent(provider.id)}/test-provider`, {
      exec_type: provider.exec_type,
      exec_location: provider.exec_location === 'remote' ? 'remote' : 'local',
    }, remoteCliProbeConfig(provider)),
    String(i18n.global.t('gui.ai.providers.test_start_failed')),
  )
}

// CLI model catalog and composition (flowgate.v02test.0097): the connection editor draws its
// kind/version/model/effort lists from the server and lets the server build the command and name.
export async function fetchCliModelCatalog(): Promise<CliModelCatalog> {
  const data = await call(
    () => getRequest<{ catalog?: CliModelCatalog }>(`${API}/ai-settings/cli-model-catalog`),
    'gui.ai.providers.catalog_load_failed',
  )
  return data.catalog ?? {}
}

export async function composeCliPreset(input: CliPresetComposeInput): Promise<CliPresetComposeResult> {
  return call(
    () => postRequest<CliPresetComposeResult>(`${API}/ai-settings/cli-preset-compose`, input),
    'gui.ai.providers.compose_failed',
  )
}

export async function parseCliPreset(cliCommand: string, kind?: string): Promise<CliPresetParseResult> {
  return call(
    () => postRequest<CliPresetParseResult>(`${API}/ai-settings/cli-preset-parse`, {
      cli_command: cliCommand,
      ...(kind ? { kind } : {}),
    }),
    'gui.ai.providers.compose_failed',
  )
}

// Read-only system AI for users who are not administrators (the "AI 관리" list shows both owners).
export async function fetchVisibleSystemAi(): Promise<VisibleSystemAi> {
  return call(() => getRequest<VisibleSystemAi>('/api/v1/system/ai-providers'), 'gui.ai.request_failed.system_load')
}

export async function fetchMyAi(): Promise<UserAiSettings> {
  return call(() => getRequest<UserAiSettings>('/api/v1/me/ai-providers'), 'gui.ai.request_failed.my_load')
}

export async function saveMyAi(providers: ProviderItem[]): Promise<UserAiSettings> {
  const wire = toWireProviders(providers)
  return call(() => putRequest<UserAiSettings>('/api/v1/me/ai-providers', { providers: wire }), 'gui.ai.request_failed.my_save', wire)
}

// flowgate.v02test.0025: one order over system AI and my AI ("AI 관리" list, every AI selection list).
export async function fetchMyAiOrder(): Promise<UserAiOrder> {
  return call(() => getRequest<UserAiOrder>('/api/v1/me/ai-order'), 'gui.ai.request_failed.order_load')
}

export async function saveMyAiOrder(order: string[]): Promise<UserAiOrder> {
  return call(() => putRequest<UserAiOrder>('/api/v1/me/ai-order', { order }), 'gui.ai.request_failed.order_save')
}

// null = follow the system default.
export async function saveMyAiDefault(providerId: string | null): Promise<UserAiSettings> {
  return call(
    () => putRequest<UserAiSettings>('/api/v1/me/ai-default', { provider_id: providerId }),
    'gui.ai.request_failed.my_default_save',
  )
}

export async function startConnectionTest(projectId: string, providerId: string): Promise<AiConnectionTest> {
  return call(
    () => postRequest<AiConnectionTest>(`${project(projectId)}/ai-connection-tests`, { provider_id: providerId }),
    String(i18n.global.t('gui.ai.providers.test_start_failed')),
  )
}

export async function fetchCurrentConnectionTest(projectId: string, providerId: string): Promise<AiConnectionTestCurrent> {
  return call(
    () => getRequest<AiConnectionTestCurrent>(`${project(projectId)}/ai-connection-tests/current`, { provider_id: providerId }),
    'gui.ai.request_failed.connection_test_load',
  )
}

// Title AI: the system setting ai_title_provider — 'off', 'executor' (the AI that ran the card/chat) or a provider id.
// Read only from the GET /system/settings row and saved alone on PATCH /system/settings (system.settings.manage).
// null = the row is not there.
export async function fetchTitleProvider(): Promise<string | null> {
  const data = await call(
    () => getRequest<{ settings?: { setting_key: string; setting_value: string | null }[] }>('/api/v1/system/settings'),
    'gui.ai.request_failed.title_provider_load',
  )
  const row = (data.settings ?? []).find((r) => r.setting_key === 'ai_title_provider')
  return row?.setting_value || null
}

export async function saveTitleProvider(value: string): Promise<void> {
  await call(
    () => patchRequest('/api/v1/system/settings', { updates: { ai_title_provider: value } }),
    'gui.ai.request_failed.title_provider_save',
  )
}

// v02test.0089: my own title AI and repeat limit (GET/PATCH /me/ai-preferences, the signed-in user only).
// The repeat limit is 1~30 (F96-11: no system ceiling); PATCH answers the same shape as GET.
export async function fetchMyAiPreferences(): Promise<MyAiPreferences> {
  return call(() => getRequest<MyAiPreferences>('/api/v1/me/ai-preferences'), 'gui.ai.request_failed.my_preferences_load')
}

export async function saveMyAiPreferences(update: MyAiPreferencesUpdate): Promise<MyAiPreferences> {
  return call(
    () => patchRequest<MyAiPreferences>('/api/v1/me/ai-preferences', update),
    'gui.ai.request_failed.my_preferences_save',
  )
}

// ── AI Evaluation ──────────────────────────────────────────────────────────────

export interface StartEvaluationInput {
  targetProviderId: string
  judgeProviderId: string
  evaluationSetId?: string | null
  locale?: string
  targetLimitMin?: TargetLimitMin
}

export async function startEvaluation(input: StartEvaluationInput): Promise<AiEvaluation> {
  return call(
    () => postRequest<AiEvaluation>(`${API}/ai-evaluations`, {
      target_provider_id: input.targetProviderId,
      judge_provider_id: input.judgeProviderId,
      evaluation_set_id: input.evaluationSetId || null,
      locale: input.locale ?? null,
      ...(input.targetLimitMin ? { target_limit_min: input.targetLimitMin } : {}),
    }),
    String(i18n.global.t('gui.ai.evaluation.start_failed')),
  )
}

export interface StartEvaluationBatchInput {
  targetProviderIds: string[]
  judgeProviderId: string
  evaluationSetId?: string | null
  locale?: string
  targetLimitMin?: TargetLimitMin
}

// Two or more targets need evaluationSetId (422 evaluation_set_required).
export async function startEvaluationBatch(input: StartEvaluationBatchInput): Promise<AiEvaluationBatchResult> {
  return call(
    () => postRequest<AiEvaluationBatchResult>(`${API}/ai-evaluations/batch`, {
      target_provider_ids: input.targetProviderIds,
      judge_provider_id: input.judgeProviderId,
      evaluation_set_id: input.evaluationSetId || null,
      locale: input.locale ?? null,
      ...(input.targetLimitMin ? { target_limit_min: input.targetLimitMin } : {}),
    }),
    'gui.ai.evaluation.start_failed',
  )
}

export interface FetchEvaluationGroupsInput {
  limit?: number
  cursor?: string | null
  q?: string
  targetProviderId?: string
}

export async function fetchEvaluationGroups(input: FetchEvaluationGroupsInput = {}): Promise<AiEvaluationGroupsResponse> {
  const params: Record<string, unknown> = { limit: input.limit ?? 20 }
  if (input.cursor) params.cursor = input.cursor
  if (input.q) params.q = input.q
  if (input.targetProviderId) params.target_provider_id = input.targetProviderId
  return call(
    () => getRequest<AiEvaluationGroupsResponse>(`${API}/ai-evaluations/groups`, params),
    'gui.ai.evaluation.load_failed',
  )
}

export async function saveEvaluationAsSet(evaluationId: string, name: string): Promise<AiEvaluationSet> {
  return call(
    () => postRequest<AiEvaluationSet>(`${API}/ai-evaluations/${encodeURIComponent(evaluationId)}/save-as-set`, { name }),
    'gui.ai.request_failed.evaluation_set_save',
  )
}

export async function fetchEvaluationHistory(
  targetProviderId?: string,
  limit = 20,
  cursor?: string | null,
): Promise<AiEvaluationHistoryResponse> {
  const params: Record<string, unknown> = { limit }
  if (targetProviderId) params.target_provider_id = targetProviderId
  if (cursor) params.cursor = cursor
  return call(
    () => getRequest<AiEvaluationHistoryResponse>(`${API}/ai-evaluations`, params),
    'gui.ai.evaluation.load_failed',
  )
}

export async function fetchEvaluationDetail(evaluationId: string): Promise<AiEvaluation> {
  return call(
    () => getRequest<AiEvaluation>(`${API}/ai-evaluations/${encodeURIComponent(evaluationId)}`),
    'gui.ai.evaluation.load_failed',
  )
}

export async function cancelEvaluation(evaluationId: string): Promise<AiEvaluation> {
  return call(
    () => postRequest<AiEvaluation>(`${API}/ai-evaluations/${encodeURIComponent(evaluationId)}/cancel`, {}),
    'gui.ai.evaluation.cancel_failed',
  )
}

export async function saveHumanReview(
  evaluationId: string,
  input: { score: number | null; comment: string | null },
): Promise<AiEvaluation> {
  return call(
    () => putRequest<AiEvaluation>(`${API}/ai-evaluations/${encodeURIComponent(evaluationId)}/human-review`, input),
    'gui.ai.request_failed.human_review_save',
  )
}

export async function listEvaluationSets(): Promise<AiEvaluationSet[]> {
  const data = await call(
    () => getRequest<{ items: AiEvaluationSet[] }>(`${API}/ai-evaluation-sets`),
    'gui.ai.request_failed.evaluation_sets_load',
  )
  return data?.items ?? []
}

export async function saveEvaluationSet(
  setId: string | null,
  input: AiEvaluationSetInput,
): Promise<AiEvaluationSet> {
  const base = `${API}/ai-evaluation-sets`
  return call(
    () => (setId
      ? putRequest<AiEvaluationSet>(`${base}/${encodeURIComponent(setId)}`, input)
      : postRequest<AiEvaluationSet>(base, input)),
    'gui.ai.request_failed.evaluation_set_save',
  )
}

export async function deleteEvaluationSet(setId: string): Promise<void> {
  await call(
    () => deleteRequest(`${API}/ai-evaluation-sets/${encodeURIComponent(setId)}`),
    'gui.ai.request_failed.evaluation_set_delete',
  )
}

// ── AI Group ───────────────────────────────────────────────────────────────────

const group = (groupId: string) => `${API}/ai-groups/${encodeURIComponent(groupId)}`

export async function listAiGroups(): Promise<AiGroup[]> {
  const data = await call(() => getRequest<{ items: AiGroup[] }>(`${API}/ai-groups`), 'gui.ai.groups.load_failed')
  return data?.items ?? []
}

export async function getAiGroup(groupId: string): Promise<AiGroup> {
  return call(() => getRequest<AiGroup>(group(groupId)), 'gui.ai.groups.load_failed')
}

export async function createAiGroup(input: AiGroupCreateInput): Promise<AiGroup> {
  return call(() => postRequest<AiGroup>(`${API}/ai-groups`, input), 'gui.ai.groups.save_failed')
}

export async function updateAiGroup(groupId: string, input: AiGroupUpdateInput): Promise<AiGroup> {
  return call(() => putRequest<AiGroup>(group(groupId), input), 'gui.ai.groups.save_failed')
}

export async function setAiGroupState(groupId: string, input: AiGroupStateInput): Promise<AiGroup> {
  return call(() => putRequest<AiGroup>(`${group(groupId)}/state`, input), 'gui.ai.groups.save_failed')
}

export async function deleteAiGroup(groupId: string): Promise<void> {
  await call(() => deleteRequest(group(groupId)), 'gui.ai.request_failed.group_delete')
}

export async function addAiGroupMember(groupId: string, providerId: string): Promise<AiGroup> {
  return call(
    () => postRequest<AiGroup>(`${group(groupId)}/members`, { provider_id: providerId }),
    'gui.ai.request_failed.member_add',
  )
}

export async function removeAiGroupMember(groupId: string, memberId: string): Promise<AiGroup> {
  return call(
    () => deleteRequest<AiGroup>(`${group(groupId)}/members/${encodeURIComponent(memberId)}`),
    'gui.ai.request_failed.member_remove',
  )
}

export async function setAiGroupMemberRoles(
  groupId: string,
  memberId: string,
  roleIds: string[],
): Promise<AiGroup> {
  return call(
    () => putRequest<AiGroup>(`${group(groupId)}/members/${encodeURIComponent(memberId)}/roles`, { role_ids: roleIds }),
    'gui.ai.request_failed.role_mapping_update',
  )
}

export async function createAiGroupRole(groupId: string, input: AiGroupRoleInput): Promise<AiGroup> {
  return call(() => postRequest<AiGroup>(`${group(groupId)}/roles`, input), 'gui.ai.request_failed.role_add')
}

export async function updateAiGroupRole(
  groupId: string,
  roleId: string,
  input: AiGroupRoleInput,
): Promise<AiGroup> {
  return call(
    () => putRequest<AiGroup>(`${group(groupId)}/roles/${encodeURIComponent(roleId)}`, input),
    'gui.ai.request_failed.role_update',
  )
}

export async function deleteAiGroupRole(groupId: string, roleId: string): Promise<AiGroup> {
  return call(
    () => deleteRequest<AiGroup>(`${group(groupId)}/roles/${encodeURIComponent(roleId)}`),
    'gui.ai.request_failed.role_delete',
  )
}

// Account role values never use provider names or the existing default-AI APIs.
type RoleRaw = Record<string, any>
export { toAiRoleValue, toCardAiRoles, aiRolePayload } from './roles/roleValues'
export async function getMyAiRoles(): Promise<MyAiRoles> {
  return toMyAiRoles(await call(() => getRequest<RoleRaw>('/api/v1/me/ai-roles'), 'gui.ai.request_failed.my_load'))
}
export async function putMyAiRoles(roles: AiRoleValues): Promise<MyAiRoles> {
  const values = Object.fromEntries(AI_ROLES.map(role => [role, aiRolePayload(roles[role])]))
  return toMyAiRoles(await call(() => putRequest<RoleRaw>('/api/v1/me/ai-roles', { roles: values }), 'gui.ai.request_failed.my_save'))
}

/** the first AI setup's answer - the Flow's cards it applied to and the account as saved
 *  (null when the server could not read it back; the caller reads it again). */
export interface FirstAiRoleSetupAnswer {
  flowId: string
  requestId: string
  replayed: boolean
  cardKeys: string[]
  account: MyAiRoles | null
}

/** Save the account's three values and apply them to every AI card of `flowId` at once (one server transaction). The
 *  same `requestId` sent again is answered once more and applied once. */
export async function applyFirstAiRoleSetup(flowId: string, requestId: string, roles: AiRoleValues): Promise<FirstAiRoleSetupAnswer> {
  const values = Object.fromEntries(AI_ROLES.map(role => [role, aiRolePayload(roles[role])]))
  const raw = await call(
    () => postRequest<RoleRaw>(`${API}/flows/${encodeURIComponent(flowId)}/ai-roles/first-setup`, { request_id: requestId, roles: values }),
    'gui.ai.request_failed.my_save',
  )
  return {
    flowId: raw.flow_id,
    requestId: raw.request_id,
    replayed: raw.replayed === true,
    cardKeys: (raw.cards ?? []).map((card: RoleRaw) => card.node_key),
    account: raw.account ? toMyAiRoles(raw.account) : null,
  }
}

export function getAiRoleProfiles(groupId: string): Promise<AiRoleProfiles> {
  return call(() => getRequest<AiRoleProfiles>(`${group(groupId)}/role-profiles`), 'gui.role_profiles.load_failed')
}
export function getAiRoleProfileOptions(groupId: string, locale: string): Promise<AiRoleProfileOptions> {
  return call(() => getRequest<AiRoleProfileOptions>(`${group(groupId)}/role-profile-options`, { locale }), 'gui.role_profiles.load_failed')
}
const profile = (groupId: string, typeKey: string) => `${group(groupId)}/role-profiles/${encodeURIComponent(typeKey)}`
export function addAiRoleProfile(groupId: string, typeKey: string): Promise<AiRoleProfiles> {
  return call(() => putRequest<AiRoleProfiles>(profile(groupId, typeKey), {}), 'gui.role_profiles.save_failed')
}
export function setAiRoleProfileCell(groupId: string, typeKey: string, role: RoleProfileRole, value: RoleProfileValue): Promise<AiRoleProfiles> {
  const body = value.kind === 'assigned' ? { kind: value.kind, provider_id: value.provider_id } : { kind: value.kind }
  return call(() => putRequest<AiRoleProfiles>(`${profile(groupId, typeKey)}/roles/${role}`, body), 'gui.role_profiles.save_failed')
}
/** Save one row's review count (null = inherit / default). Separate from the AI cells; answered with the profiles. */
export function setAiRoleProfileReviewCount(groupId: string, typeKey: string, value: number | null): Promise<AiRoleProfiles> {
  return call(() => putRequest<AiRoleProfiles>(`${profile(groupId, typeKey)}/review-count`, { review_count: value }), 'gui.role_profiles.save_failed')
}
export function deleteAiRoleProfile(groupId: string, typeKey: string): Promise<AiRoleProfiles> {
  return call(() => deleteRequest<AiRoleProfiles>(profile(groupId, typeKey)), 'gui.role_profiles.save_failed')
}
