import { getRequest, postRequest, putRequest } from '@shared/api'
export interface Message { role: 'user' | 'assistant'; content: string }
export interface Reply { message: string; choices: { label: string; recommended: boolean }[]; policy: string | null }
export interface Result { status: 'running' | 'completed' | 'failed'; reply?: Reply; error_code?: string }
/** flowgate.v02test.0057 F57-4: the sections of the policy layer. `qa` is the question policy. */
export type PolicySectionKey = 'qa' | 'report' | 'test'
export interface PolicySectionState {
  section: PolicySectionKey
  body: string
  /** The section's policy-AI check is on. */
  enabled: boolean
  /** The AI that runs the check; null = the review AI setting decides. */
  provider_id: string | null
  updated_at: string | null
}
export interface PolicySectionPatch { body?: string; enabled?: boolean | null; provider_id?: string | null }
const path = '/api/v1/me/question-policy'
const sectionsPath = '/api/v1/me/policy-sections'
// The question policy keeps its own route (it reads and writes the qa section); the other sections use theirs.
export const loadPolicy = async () => (await getRequest<{ body: string; updated_at: string | null }>(path)).data
export const savePolicy = async (body: string) => (await putRequest<{ body: string }>(path, { body })).data
export const loadSections = async () => (await getRequest<{ sections: PolicySectionState[]; max_chars: number }>(sectionsPath)).data.sections
export const saveSection = async (section: PolicySectionKey, patch: PolicySectionPatch) =>
  (await putRequest<PolicySectionState>(sectionsPath + '/' + section, patch)).data
export const loadProviders = async () => (await getRequest<{ providers: { id: string; name: string }[] }>(path + '/assistant/providers')).data.providers
/** `section` is sent only for a section other than the question policy, so a qa request stays as it was. */
export const startAssistant = async (provider_id: string, body: string, messages: Message[], locale: string, section: PolicySectionKey = 'qa') =>
  (await postRequest<{ request_id: string }>(path + '/assistant', { provider_id, body, messages, locale, ...(section === 'qa' ? {} : { section }) })).data
export const assistantResult = async (id: string) => (await getRequest<Result>(path + '/assistant/' + encodeURIComponent(id))).data
