// A recording in voice-message mode is uploaded to the Flow and sent with its transcript and audio id; when the message
// cannot go out now, the transcript goes back into the input and the unsent upload is removed.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { installMicrophone, type MicrophoneFake } from '@testkit/browser/microphoneFake'
import {
  AUDIO_ID, AUDIO_WIRE, CHAT, FLOW, input, mic, mountVoiceComposer, prepareVoice,
} from '@testkit/seed/features/conversation/voiceComposerFixture'

const UPLOAD = `/api/v1/flows/${FLOW}/message-audio`
let fake: MicrophoneFake

beforeEach(() => {
  prepareVoice({ settings: { voice_action: 'audio' } })
  fake = installMicrophone()
  apiFake.on('POST /api/v1/flows/:id/message-audio', apiFake.ok({ ok: true, audio: AUDIO_WIRE, elapsed_ms: 900 }))
})
afterEach(() => fake.remove())

describe('voice message mode: the recording is sent as a voice message', () => {
  it('uploads to the Flow and sends the transcript with the audio id; typed text stays', async () => {
    const onSend = vi.fn(async () => true)
    const w = await mountVoiceComposer({ onSend })
    await settle(3)
    expect(mic(w).attributes('title')).toBe('음성 그대로 보내기 · small')
    await w.get('[data-test="conv-input"]').setValue('따로 쓰던 글')
    await mic(w).trigger('click')
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    expect(apiFake.requests.some((request) => request.method === 'POST' && request.path === UPLOAD)).toBe(true)
    expect(onSend).toHaveBeenCalledTimes(1)
    const [text, snapshot] = onSend.mock.calls[0] as unknown as [string, { audio?: string; body: string }]
    expect(text).toBe(AUDIO_WIRE.text)
    expect(snapshot).toMatchObject({ body: AUDIO_WIRE.text, audio: AUDIO_ID, owner: { userId: 'guest', projectId: 'p', groupId: FLOW, chatId: CHAT } })
    expect(input(w).value).toBe('따로 쓰던 글')
  })

  it('when the message cannot go out now, the transcript is kept in the input and the upload removed', async () => {
    const onSend = vi.fn(async () => true)
    const w = await mountVoiceComposer({ onSend, aiPickStatus: 'loading' })
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    expect(onSend).not.toHaveBeenCalled()
    expect(apiFake.requests.some((request) => request.method === 'DELETE' && request.path === `${UPLOAD}/${AUDIO_ID}`)).toBe(true)
    expect(input(w).value).toBe(AUDIO_WIRE.text)
  })
})
