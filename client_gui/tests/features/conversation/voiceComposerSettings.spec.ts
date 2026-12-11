import { downloadCapture } from '@testkit/browser/downloadCapture'
import { mediaPlaybackFake } from '@testkit/browser/mediaPlaybackFake'
// The voice section of the settings of the chat composer (the action after a recording, the service and model, realtime, install by an
// administrator) and a voice message's player, which fetches the recording through the session on the first press.
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { AUDIO_ID, AUDIO_WIRE, VOICE_SERVICES, prepareVoice } from '@testkit/seed/features/conversation/voiceComposerFixture'
import ComposerVoiceSettings from '@/features/conversation/ComposerVoiceSettings.vue'
import TimelineAudio from '@/features/conversation/TimelineAudio.vue'

const patches = () => apiFake.requests.filter((request) => request.method === 'PATCH')
const mountSettings = async () => (await mountApp(ComposerVoiceSettings)).wrapper

describe('voice section of the settings', () => {
  it('saves the after-recording action at once', async () => {
    prepareVoice()
    apiFake.on('PATCH /api/v1/me/ui-settings', apiFake.ok({ settings: { voice_action: 'audio' } }))
    const w = await mountSettings()
    await settle(3)
    await w.get('[data-test="conv-voice-action-audio"]').trigger('click')
    await settle(3)
    expect(patches().map((request) => request.body)).toEqual([{ voice_action: 'audio' }])
    expect(w.get('[data-test="conv-voice-action-audio"]').classes()).toContain('on')
  })

  it('a user sees installed models only; realtime is off for a model without it', async () => {
    prepareVoice({ services: [{ ...VOICE_SERVICES[0], models: [VOICE_SERVICES[0].models[0]] }] })
    const w = await mountSettings()
    await settle(3)
    await w.get('[data-test="conv-voice-model"]').trigger('click')
    await settle(1)
    expect(w.findAll('[data-test="conv-voice-model-list"] [data-model]').map((row) => row.attributes('data-model'))).toEqual(['small'])
    expect(w.find('[data-test^="conv-voice-install-"]').exists()).toBe(false)
    expect(w.get('[data-test="conv-voice-realtime"]').attributes('disabled')).toBeDefined()
  })

  it('a user sees the administrator-off note while voice input is off', async () => {
    prepareVoice({ status: { state: 'off', enabled: false } })
    const w = await mountSettings()
    await settle(3)
    expect(w.find('[data-test="conv-voice-admin-off"]').exists()).toBe(true)
  })

  it('an administrator installs a model of another service in place', async () => {
    prepareVoice({ status: { can_manage: true } })
    apiFake.on('POST /api/v1/voice/installs', apiFake.ok({ ok: true, install_id: 'vi_1' }))
    apiFake.on('GET /api/v1/voice/installs/:id', apiFake.ok({ install_id: 'vi_1', service: 'sherpa-onnx', model: 'zipformer-en-20m', step: 'downloading', received_bytes: 10, total_bytes: 100, done: false, error: null }))
    const w = await mountSettings()
    await settle(3)
    await w.get('[data-test="conv-voice-service"]').trigger('click')
    await w.get('[data-service="sherpa-onnx"]').trigger('click')
    await settle(3)
    // Not installed yet: the model list opens with Install, and the current model stays in use meanwhile.
    expect(w.get('[data-test="conv-voice-model"]').text()).toContain('설치할 모델 고르기')
    expect(patches()).toHaveLength(0)
    await w.get('[data-test="conv-voice-install-zipformer-en-20m"]').trigger('click')
    await settle(3)
    const install = apiFake.requests.find((request) => request.method === 'POST' && request.path === '/api/v1/voice/installs')
    expect(install?.body).toEqual({ service: 'sherpa-onnx', model: 'zipformer-en-20m' })
    expect(w.find('[data-test="conv-voice-install-cancel"]').exists()).toBe(true)
  })

  it('picking an installed model saves the pair', async () => {
    const medium = { ...VOICE_SERVICES[0].models[0], id: 'medium', name: 'medium', is_default: false }
    prepareVoice({ services: [{ ...VOICE_SERVICES[0], models: [VOICE_SERVICES[0].models[0], medium] }] })
    apiFake.on('PATCH /api/v1/me/ui-settings', apiFake.ok({ settings: { voice_service: 'whisper.cpp', voice_model: 'medium' } }))
    const w = await mountSettings()
    await settle(3)
    await w.get('[data-test="conv-voice-model"]').trigger('click')
    await settle(1)
    await w.get('[data-model="medium"]').trigger('click')
    await settle(3)
    expect(patches().map((request) => request.body)).toEqual([{ voice_service: 'whisper.cpp', voice_model: 'medium', voice_realtime: false }])
  })
})

describe('voice message player', () => {
  beforeEach(() => {
    // jsdom has no media playback; the player's own controls are not needed here.
    downloadCapture()
    mediaPlaybackFake()
  })

  it('fetches the recording through the session on the first press and plays it', async () => {
    apiFake.on('GET /api/v1/flows/:id/message-audio/:aid/content', apiFake.ok('m4a'))
    const audio = { audioId: AUDIO_ID, mediaType: 'audio/mp4', size: 9, text: AUDIO_WIRE.text, url: AUDIO_WIRE.url }
    const { wrapper: w } = await mountApp(TimelineAudio, { props: { audio } })
    expect(apiFake.requests).toHaveLength(0)
    await w.get('[data-test="tl-audio-play"]').trigger('click')
    await settle(3)
    expect(apiFake.sequence()).toEqual([`GET ${AUDIO_WIRE.url}`])
    expect(w.get('[data-test="tl-audio-player"]').attributes('src')).toMatch(/^blob:/)
  })
})
