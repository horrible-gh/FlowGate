import { describe, expect, it } from 'vitest'
import { voiceReasonText } from '@/features/conversation/voice/messages'

describe('voiceReasonText', () => {
  const t = (key: string) => `T:${key}`
  it('shows the Windows-only reason through its key once the key exists', () => {
    expect(voiceReasonText('This release requires Windows x64', t, () => true)).toBe('T:gui.voice.unavailable_windows')
    expect(voiceReasonText('This release requires Windows x64', t, () => false)).toBe('This release requires Windows x64')
    expect(voiceReasonText('other', t, () => true)).toBe('other')
    expect(voiceReasonText(null, t, () => true)).toBe('')
  })
})
