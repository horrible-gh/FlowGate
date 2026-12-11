// A recording stays bound to the chat, Flow and login it started in: navigation, a changed login or a late start discards
// its upload or transcript, and the upload that arrives late is removed rather than sent.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { installMicrophone, type MicrophoneFake } from '@testkit/browser/microphoneFake'
import {
  AUDIO_ID, AUDIO_WIRE, FLOW, input, mic, mountVoiceComposer, prepareVoice,
} from '@testkit/seed/features/conversation/voiceComposerFixture'

const UPLOAD = `/api/v1/flows/${FLOW}/message-audio`
let fake: MicrophoneFake

beforeEach(() => {
  fake = installMicrophone()
})
afterEach(() => fake.remove())

/** Starts and stops one recording of the composer (voice-message mode). */
async function recordOnce(w: Awaited<ReturnType<typeof mountVoiceComposer>>): Promise<void> {
  await mic(w).trigger('click')
  await settle(3)
  await mic(w).trigger('click')
  await settle(3)
}

describe('voice stays bound to its recording owner', () => {
  it.each([
    { groupId: 'p.m.0002', chatId: 'p.m.0002.0001-CH' },
    { chatId: 'p.m.0001.0003-CH' },
    { chatId: null, draftIntentId: 'new-chat' },
  ])('discards a late upload after navigation to %j, even after returning', async (target) => {
    prepareVoice({ settings: { voice_action: 'audio' } })
    const upload = apiFake.hold()
    apiFake.on('POST /api/v1/flows/:id/message-audio', upload.reply)
    const onSend = vi.fn(async () => true)
    const w = await mountVoiceComposer({ onSend })
    await settle(3)
    await recordOnce(w)
    expect(apiFake.requests.some((request) => request.method === 'POST' && request.path === UPLOAD)).toBe(true)
    await w.setProps(target)
    await w.setProps({ groupId: FLOW, chatId: 'p.m.0001.0002-CH', draftIntentId: undefined })
    upload.release(apiFake.ok({ ok: true, audio: AUDIO_WIRE, elapsed_ms: 900 }))
    await settle(3)
    expect(onSend).not.toHaveBeenCalled()
    expect(input(w).value).toBe('')
    expect(apiFake.requests.some((request) => request.method === 'DELETE' && request.path === `${UPLOAD}/${AUDIO_ID}`)).toBe(true)
  })

  it('checks a changed login even without reactive prop changes', async () => {
    prepareVoice({ settings: { voice_action: 'audio' } })
    const upload = apiFake.hold()
    apiFake.on('POST /api/v1/flows/:id/message-audio', upload.reply)
    const onSend = vi.fn(async () => true)
    const w = await mountVoiceComposer({ onSend })
    const authWindow = window as unknown as { __accessToken__?: string }
    const previous = authWindow.__accessToken__
    try {
      await settle(3)
      await recordOnce(w)
      authWindow.__accessToken__ = `x.${btoa(JSON.stringify({ sub: 'another-user' }))}.x`
      upload.release(apiFake.ok({ ok: true, audio: AUDIO_WIRE, elapsed_ms: 900 }))
      await settle(3)
      expect(onSend).not.toHaveBeenCalled()
      expect(input(w).value).toBe('')
    } finally {
      authWindow.__accessToken__ = previous
    }
  })

  it('does not insert a delayed transcript into another chat', async () => {
    prepareVoice()
    const transcript = apiFake.hold()
    apiFake.on('POST /api/v1/voice/transcriptions', transcript.reply)
    const w = await mountVoiceComposer()
    await settle(3)
    await recordOnce(w)
    await w.setProps({ chatId: 'p.m.0001.0003-CH' })
    await w.get('[data-test="conv-input"]').setValue('new draft')
    transcript.release(apiFake.ok({ text: 'old transcript' }))
    await settle(3)
    expect(input(w).value).toBe('new draft')
  })

  it('cancels recording on navigation before upload begins', async () => {
    prepareVoice({ settings: { voice_action: 'audio' } })
    const w = await mountVoiceComposer()
    await settle(3)
    await mic(w).trigger('click')
    await settle(3)
    await w.setProps({ chatId: 'p.m.0001.0003-CH' })
    await settle(3)
    expect(fake.recorders[0].stopped).toBe(true)
    expect(apiFake.requests.some((request) => request.method === 'POST' && request.path === UPLOAD)).toBe(false)
  })

  it('a late microphone start cannot cancel the new recording', async () => {
    prepareVoice()
    const w = await mountVoiceComposer()
    await settle(3)
    const late = fake.holdNext()
    await mic(w).trigger('click')
    await settle(2)
    await w.setProps({ chatId: 'p.m.0001.0003-CH' })
    await settle(2)
    await mic(w).trigger('click')
    await settle(3)
    late.release()
    await settle(5)
    expect(fake.recorders.filter((recorder) => recorder.state === 'recording')).toHaveLength(1)
    expect(fake.recorders.filter((recorder) => recorder.stopped)).toHaveLength(1)
    expect(w.find('[data-test="conv-voice-pill"]').exists()).toBe(true)
  })
})
