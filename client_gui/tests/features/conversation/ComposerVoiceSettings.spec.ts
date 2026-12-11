import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import ComposerVoiceSettings from '@/features/conversation/ComposerVoiceSettings.vue'
import { resetVoiceStore } from '@/features/conversation/voice/voiceStore'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import {
  VOICE_INSTALL_START, VOICE_SET_DEFAULT, modelWire, serveVoice, serviceWire, statusWire, ON_STATUS,
} from '@testkit/seed/features/settings/views/voiceReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(resetVoiceStore)
afterEach(resetVoiceStore)

describe('voice settings of the chat composer', () => {
  it('installs from the composer without an acknowledgement step', async () => {
    // The install poll timer stays fake, so nothing reads the install again after the test.
    fakeClock()
    serveVoice(statusWire(), { services: [serviceWire('sherpa-onnx', [modelWire('zipformer-en-20m')])] })
    const start = apiFake.on(VOICE_INSTALL_START, apiFake.ok({ install_id: 'vi_composer' }))
    const setDefault = apiFake.on(VOICE_SET_DEFAULT, apiFake.ok(ON_STATUS))
    const { wrapper } = await mountApp(ComposerVoiceSettings)
    await waitUntil(() => wrapper.find('[data-test="conv-voice-model"]').exists())
    await wrapper.get('[data-test="conv-voice-model"]').trigger('click')
    const button = wrapper.get('[data-test="conv-voice-install-zipformer-en-20m"]')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="voice-license-notice"] input').exists()).toBe(false)
    await button.trigger('click')
    await settle()
    expect(start.requests.map(r => r.body)).toEqual([{ service: 'sherpa-onnx', model: 'zipformer-en-20m' }])
    expect(setDefault.requests).toHaveLength(0)
  })
})
