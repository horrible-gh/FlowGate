// F130: the API services the AI connection window offers. Each one is only a way to fill the stored
// fields (kind, base URL, model); the server knows nothing about "presets". Gemini and any other
// OpenAI-compatible endpoint are saved as kind `custom`, which the engine calls as
// `{base_url}/chat/completions` with a Bearer key; kind `claude` is called as `{base_url}/v1/messages`.

export type ApiServiceId = 'claude' | 'openai' | 'gemini' | 'custom'

export interface ApiService {
  id: ApiServiceId
  kind: 'claude' | 'openai' | 'custom'
  label: string
  baseUrl: string
  // Filled when the model field is still blank (or still the previous service's default).
  defaultModel: string
  // Offered in the model field's suggestion list; the field always accepts any text.
  models: string[]
}

export const GEMINI_BASE_URL = 'https://generativelanguage.googleapis.com/v1beta/openai'

export const API_SERVICES: ApiService[] = [
  {
    id: 'claude', kind: 'claude', label: 'Claude (Anthropic)', baseUrl: 'https://api.anthropic.com',
    defaultModel: 'claude-sonnet-5-5', models: ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5'],
  },
  {
    id: 'openai', kind: 'openai', label: 'GPT (OpenAI)', baseUrl: 'https://api.openai.com/v1',
    defaultModel: 'gpt-5', models: ['gpt-5', 'gpt-5-mini'],
  },
  {
    id: 'gemini', kind: 'custom', label: 'Gemini (Google)', baseUrl: GEMINI_BASE_URL,
    defaultModel: '', models: ['gemini-2.5-pro', 'gemini-2.5-flash'],
  },
  { id: 'custom', kind: 'custom', label: '', baseUrl: '', defaultModel: '', models: [] },
]

export function apiService(id: ApiServiceId): ApiService {
  return API_SERVICES.find((service) => service.id === id) ?? API_SERVICES[API_SERVICES.length - 1]
}

const sameUrl = (a: string | null | undefined, b: string) =>
  (a ?? '').trim().replace(/\/+$/, '').toLowerCase() === b.toLowerCase()

// Which service a saved API connection opens as. A custom kind pointing at Google's
// OpenAI-compatible endpoint is Gemini; any other custom one is Manual entry.
export function detectApiService(kind: string, baseUrl: string | null | undefined): ApiServiceId {
  if (kind === 'claude') return 'claude'
  if (kind === 'openai') return 'openai'
  if (sameUrl(baseUrl, GEMINI_BASE_URL)) return 'gemini'
  return 'custom'
}

// Same rule as the server's is_valid_api_base_url: http(s)://host, no spaces, user info,
// query or fragment (the transport appends the API path to it).
export function isValidApiBaseUrl(value: string | null | undefined): boolean {
  const text = (value ?? '').trim()
  if (!text || /\s/.test(text)) return false
  const match = /^(https?):\/\/([^/?#]*)([^?#]*)$/i.exec(text)
  if (!match) return false
  const authority = match[2]
  if (!authority || authority.includes('@')) return false
  const hostPort = /^(\[[0-9a-f:.]+\]|[^:[\]]+)(?::(\d{1,5}))?$/i.exec(authority)
  if (!hostPort) return false
  return hostPort[2] === undefined || Number(hostPort[2]) <= 65535
}
