import { describe, expect, it } from 'vitest'
import { toVoiceCatalog } from '@/features/conversation/voice/api'

describe('voice catalog license fields', () => {
  it('reads license_url per component and notice_keys per service', () => {
    const [service] = toVoiceCatalog({ services: [{
      id: 'whisper', name: 'whisper.cpp', license: 'MIT', models: [],
      components: [
        { filename: 'whisper-bin-x64.zip', component_type: 'engine', license: 'MIT', distribution: 'direct', url: 'https://u', license_url: 'https://l' },
        { filename: 'jfk.wav', component_type: 'sample', license: '', distribution: 'direct', url: 'https://s' },
      ],
      notice_keys: ['vcpp_runtime', 7, ''],
    }] })
    expect(service.components?.map((c) => c.licenseUrl)).toEqual(['https://l', null])
    expect(service.noticeKeys).toEqual(['vcpp_runtime'])
  })

  it('defaults to no notice keys when the server sends none', () => {
    const [service] = toVoiceCatalog({ services: [{ id: 'vosk', models: [], components: [{ filename: 'a.zip' }] }] })
    expect(service.noticeKeys).toEqual([])
    expect(service.components?.[0].licenseUrl).toBeNull()
  })
})
