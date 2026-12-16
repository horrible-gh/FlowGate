// Mounts the chat settings window (ComposerSettings) with its providers, and answers the signed-in person's AI preferences.
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ComposerSettings from '@/features/conversation/ComposerSettings.vue'

export const prefs = {
  title_provider: 'auto',
  title_provider_effective: 'p2',
  repeat_count_max: null,
  repeat_count_max_effective: 5,
  repeat_count_default: 5,
  repeat_count_min: 1,
  repeat_count_hard_max: 30,
}

export const providers = [
  { id: 'p1', name: 'Claude Haiku 5.5 (AG)', owner: 'user' as const },
  { id: 'p2', name: 'Codex GPT 6.1 Sol(AG)', owner: 'system' as const },
]

/**
 * GET /me/ai-preferences answers `stored` for the first read (when given) and the defaults after it; PATCH echoes the
 * defaults with the change applied. A later registration of the same route wins.
 */
export function serveAiPrefs(stored?: Record<string, unknown>): void {
  const reads = stored ? [apiFake.ok({ ...prefs, ...stored }), apiFake.ok({ ...prefs })] : [apiFake.ok({ ...prefs })]
  apiFake.on('GET /api/v1/me/ai-preferences', ...reads)
  apiFake.on('PATCH /api/v1/me/ai-preferences', (request: RecordedRequest) => {
    const update = request.body as Record<string, unknown>
    return apiFake.ok({ ...prefs, ...update, repeat_count_max_effective: (update.repeat_count_max as number | null | undefined) ?? 5 })
  })
}

export async function mountSettings(extra: Record<string, unknown> = {}): Promise<VueWrapper> {
  const { wrapper } = await mountApp(ComposerSettings, {
    props: { settings: { ...DEFAULT_CHAT_SETTINGS }, saving: false, hasProviders: true, providers, selectedProviderId: 'p1', ...extra },
    stubs: { ComposerVoiceSettings: true },
  })
  return wrapper
}
