// Shared fixtures of the composer voice specs: the voice routes the chat answers with (status, catalog, personal settings,
// transcription, voice message upload and removal), a catalog of two services, the Flow / chat ids and the composer mount.
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { mountComposer } from '@testkit/seed/features/conversation/composerQuickRowHarness'
import i18n from '@shared/i18n'
import { installVoiceMessages } from '@/features/conversation/voice/messages'
import { resetVoiceStore } from '@/features/conversation/voice/voiceStore'

export const FLOW = 'p.m.0001'
export const CHAT = 'p.m.0001.0002-CH'
/** A voice message as the server sends it (the upload's answer). */
export const AUDIO_WIRE = { audio_id: `aud_${'b'.repeat(32)}`, media_type: 'audio/mp4', size: 9, text: '오늘 회의 정리해 줘', url: `/api/v1/flows/${FLOW}/message-audio/aud_b/content` }
export const AUDIO_ID = AUDIO_WIRE.audio_id

const model = (id: string, extra: Record<string, unknown> = {}) => ({
  id, name: id, size_bytes: 487601967, installed: true, realtime: false, is_default: false, available: true, unavailable_reason: null, languages: [], ...extra,
})

/** Two services: whisper.cpp (small in use, base not installed) and sherpa-onnx (a realtime model, not installed). */
export const VOICE_SERVICES = [
  { id: 'whisper.cpp', name: 'whisper.cpp', version: '1.8.2', license: 'MIT', installed: true, available: true, unavailable_reason: null,
    models: [model('small', { is_default: true }), model('base', { installed: false, size_bytes: 147951465 })] },
  { id: 'sherpa-onnx', name: 'sherpa-onnx', version: '1.12.20', license: 'Apache-2.0', installed: false, available: true, unavailable_reason: null,
    models: [model('zipformer-en-20m', { installed: false, realtime: true })] },
]

export const voiceStatus = (extra: Record<string, unknown> = {}) => ({
  enabled: true, state: 'on', default: { service: 'whisper.cpp', model: 'small' }, error: null, can_manage: false, retired: [], ...extra,
})

export interface VoiceServe {
  status?: Record<string, unknown>
  services?: unknown[]
  settings?: Record<string, unknown>
}

/** The voice answers of a chat that mounts the composer: status, catalog, personal settings, and removal of a voice message. */
export function serveVoice(options: VoiceServe = {}): void {
  apiFake.on('GET /api/v1/voice/status', apiFake.ok(voiceStatus(options.status)))
  apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ ok: true, services: options.services ?? VOICE_SERVICES }))
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: { voice_action: 'text', voice_service: '', voice_model: '', voice_realtime: false, ...options.settings } }))
  apiFake.on('DELETE /api/v1/flows/:id/message-audio/:aid', apiFake.ok({ ok: true }))
}

/** Clears the voice store, answers the composer's reads and the voice answers, and merges the voice texts. */
export function prepareVoice(options: VoiceServe = {}): void {
  resetVoiceStore()
  serveComposerReplies([])
  serveVoice(options)
  installVoiceMessages(i18n.global)
}

/** The composer of the chat CHAT in the Flow FLOW of project `p`. */
export function mountVoiceComposer(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  return mountComposer({ chatId: CHAT, projectId: 'p', groupId: FLOW, ...props })
}

export const input = (w: VueWrapper) => w.get('[data-test="conv-input"]').element as HTMLTextAreaElement
export const mic = (w: VueWrapper) => w.find('[data-test="conv-voice-mic"]')
