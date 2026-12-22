// Voice input in the chat composer: the mic is offered and pressable by its state, and a recording turns into text that
// goes after what is typed, or is refused with the reason the server or the microphone gave.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { httpError } from '@testkit/network/httpErrors'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { installMicrophone, type MicrophoneFake } from '@testkit/browser/microphoneFake'
import { FLOW, input, mic, mountVoiceComposer, prepareVoice } from '@testkit/seed/features/conversation/voiceComposerFixture'

let fake: MicrophoneFake

beforeEach(() => {
  prepareVoice()
  fake = installMicrophone()
})
afterEach(() => fake.remove())

describe('the mic in the composer', () => {
  it('is not offered to a user before installation', async () => {
    prepareVoice({ status: { state: 'not_installed', enabled: false, default: null }, services: [] })
    const w = await mountVoiceComposer()
    await settle(3)
    expect(mic(w).exists()).toBe(false)
  })

  it('names the model in use and is pressable while voice input is on', async () => {
    const w = await mountVoiceComposer()
    await settle(3)
    expect(mic(w).attributes('title')).toBe('음성 입력 · small')
    expect(mic(w).attributes('disabled')).toBeUndefined()
  })

  it('stays visible but cannot be pressed while an administrator has it off', async () => {
    prepareVoice({ status: { state: 'off', enabled: false } })
    const w = await mountVoiceComposer()
    await settle(3)
    expect(mic(w).attributes('title')).toBe('음성 입력 · 관리자가 꺼 둠')
    expect(mic(w).attributes('disabled')).toBeDefined()
  })
})

describe('the transcript goes into the input', () => {
  it('records, shows the pill, then puts the transcript after what is typed', async () => {
    apiFake.on('POST /api/v1/voice/transcriptions', apiFake.ok({ text: '정리해 줘', elapsed_ms: 2100, service: 'whisper.cpp', model: 'small' }))
    const w = await mountVoiceComposer()
    await settle(3)
    await w.get('[data-test="conv-input"]').setValue('오늘 회의')
    await mic(w).trigger('click')
    await settle(3)
    expect(w.find('[data-test="conv-voice-pill"]').text()).toContain('small')
    await mic(w).trigger('click')
    await settle(3)
    expect(fake.recorders[0].stopped).toBe(true)
    const transcriptions = apiFake.requests.filter((request) => request.path === '/api/v1/voice/transcriptions')
    expect(transcriptions).toHaveLength(1)
    expect((transcriptions[0].body as Record<string, File>).file.name).toBe('recording.webm')
    expect(transcriptions[0].query).toEqual({ flow_id: FLOW })
    expect(input(w).value).toBe('오늘 회의 정리해 줘')
    expect(w.find('[data-test="conv-voice-pill"]').exists()).toBe(false)
  })

  it('the discard button throws the recording away without transcribing', async () => {
    const w = await mountVoiceComposer()
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    await w.get('[data-test="conv-voice-discard"]').trigger('click')
    await settle(3)
    expect(fake.recorders[0].stopped).toBe(true)
    expect(apiFake.requests.some((request) => request.path === '/api/v1/voice/transcriptions')).toBe(false)
    expect(w.find('[data-test="conv-voice-pill"]').exists()).toBe(false)
  })

  it('says why when the server refuses (voice switched off meanwhile)', async () => {
    apiFake.on('POST /api/v1/voice/transcriptions', httpError(409, { ok: false, error: { code: 'voice_disabled', message: 'off' } }))
    const w = await mountVoiceComposer()
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    expect(w.get('[data-test="conv-voice-notice"]').text()).toContain('음성 입력이 꺼져 있습니다.')
    expect(input(w).value).toBe('')
  })

  it('a denied microphone is explained', async () => {
    fake.failNext('NotAllowedError')
    const w = await mountVoiceComposer()
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    expect(w.get('[data-test="conv-voice-notice"]').text()).toContain('마이크 사용이 허용되지 않았습니다')
  })
})
