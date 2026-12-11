import { describe, expect, it } from 'vitest'
import { VOICE_MESSAGES, voiceErrorKey } from '@/features/conversation/voice/messages'

// The platform-specific catalog replaced the Windows-only reason (server/VOICE_API.md, Installation and storage).
describe('voice platform refusal', () => {
  it('localizes the platform error and uses the general key for missing or unknown codes', () => {
    const code = 'voice_platform_unsupported'
    const key = 'gui.voice.errors.voice_platform_unsupported'
    expect(voiceErrorKey(code, candidate => candidate === key)).toBe(key)
    expect(voiceErrorKey(code, () => false)).toBe('gui.voice.errors.failed')
    expect(voiceErrorKey('other', () => false)).toBe('gui.voice.errors.failed')
    expect(voiceErrorKey(null, () => true)).toBe('gui.voice.errors.failed')
    expect(VOICE_MESSAGES.ko.errors[code]).toBe('이 서버에서는 쓸 수 없습니다.')
    expect(VOICE_MESSAGES.en.errors[code]).toBe('Not available on this server.')
    expect(VOICE_MESSAGES.ja.errors[code]).toBe('このサーバーでは使用できません。')
  })
})
