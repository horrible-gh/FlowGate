// Voice input requests of the status, the catalog and the administrator (install, remove) against the server contract in
// server/VOICE_API.md: the status and catalog answers, the server's error codes, and the terms of models and services.
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { CATALOG } from '@testkit/seed/features/conversation/voiceCatalogFixture'
import { VoiceRequestError, fetchVoiceCatalog, fetchVoiceStatus, removeVoiceModel, startVoiceInstall } from '@/features/conversation/voice/api'

describe('status and catalog', () => {
  it('maps status, including the default selection and can_manage', async () => {
    apiFake.on('GET /api/v1/voice/status', apiFake.ok({ ok: true, enabled: true, state: 'on', default: { service: 'whisper.cpp', model: 'small' }, error: null, can_manage: true }))
    const status = await fetchVoiceStatus()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/voice/status'])
    expect(status).toEqual({ enabled: true, state: 'on', defaultSelection: { service: 'whisper.cpp', model: 'small' }, error: null, canManage: true, retired: [] })
  })

  it('treats an unknown state as an error and a missing default as none', async () => {
    apiFake.on('GET /api/v1/voice/status', apiFake.ok({ state: 'weird', default: null }))
    expect(await fetchVoiceStatus()).toMatchObject({ state: 'error', defaultSelection: null, enabled: false, canManage: false, retired: [] })
  })

  it('maps retired models reported by the server (shown as no longer supported)', async () => {
    apiFake.on('GET /api/v1/voice/status', apiFake.ok({ state: 'off', default: null, can_manage: true, retired: [
      { service: 'sherpa-onnx', model: 'sensevoice-small-int8', name: 'SenseVoiceSmall int8', status: 'retired', installed: true, was_default: false },
      { bogus: true },
    ] }))
    expect((await fetchVoiceStatus()).retired).toEqual([
      { service: 'sherpa-onnx', model: 'sensevoice-small-int8', name: 'SenseVoiceSmall int8', installed: true, wasDefault: false },
    ])
  })

  it('maps the two-level catalog (service then models)', async () => {
    apiFake.on('GET /api/v1/voice/catalog', apiFake.ok(CATALOG))
    const services = await fetchVoiceCatalog()
    expect(services.map((s) => s.id)).toEqual(['whisper.cpp', 'sherpa-onnx'])
    expect(services[0].models[0]).toMatchObject({ id: 'small', sizeBytes: 487601967, installed: true, isDefault: true, realtime: false })
    expect(services[1].models[0]).toMatchObject({ realtime: true })
  })
})

describe('administration', () => {
  it('starts an installation with the pair and returns its id', async () => {
    apiFake.on('POST /api/v1/voice/installs', apiFake.ok({ ok: true, install_id: 'vi_1' }))
    expect(await startVoiceInstall({ service: 'whisper.cpp', model: 'base' })).toBe('vi_1')
    expect(apiFake.requests[0].body).toEqual({ service: 'whisper.cpp', model: 'base' })
  })

  it('deletes a model by its path and reports what went with it', async () => {
    apiFake.on('DELETE /api/v1/voice/services/:service/models/:model', apiFake.ok({ ok: true, service_removed: true, voice_disabled: false }))
    expect(await removeVoiceModel({ service: 'whisper.cpp', model: 'small' })).toEqual({ serviceRemoved: true, voiceDisabled: false })
    expect(apiFake.sequence()).toEqual(['DELETE /api/v1/voice/services/whisper.cpp/models/small'])
  })

  it('keeps the server error code', async () => {
    apiFake.on('POST /api/v1/voice/installs', httpError(507, { ok: false, error: { code: 'voice_disk_full', message: 'Insufficient disk space' } }))
    const error = await startVoiceInstall({ service: 'whisper.cpp', model: 'base' }).catch((e) => e)
    expect(error).toBeInstanceOf(VoiceRequestError)
    expect(error).toMatchObject({ code: 'voice_disk_full', status: 507 })
  })

  it('names a request that never reached the server', async () => {
    const clock = fakeClock()
    fixedRandom(0)
    const recovery = apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    apiFake.on('POST /api/v1/voice/installs', networkError())
    expect(await startVoiceInstall({ service: 'whisper.cpp', model: 'base' }).catch((e) => e.code)).toBe('network')
    await clock.advance(5_000)
    expect(recovery.requests).toHaveLength(1)
  })
})

describe('the terms of models and services in the catalog', () => {
  it('preserves model terms independently of engine terms and installs without an acknowledgement field', async () => {
    apiFake.on('GET /api/v1/voice/catalog', apiFake.ok({ services: [{ id: 'sherpa-onnx', license: 'Apache-2.0', components: [
      { filename: 'ffmpeg.zip', component_type: 'ffmpeg', license: 'GPL-3.0-or-later', distribution: 'direct-upstream-only', url: 'https://example.test/ffmpeg', license_url: null },
      { filename: 'sherpa.zip', component_type: 'engine', license: 'Apache-2.0', distribution: 'direct-upstream-only', url: 'https://example.test/sherpa', license_url: 'https://example.test/LICENSE' },
    ], notice_keys: ['onnxruntime_notices'], native_notices: ['onnxruntime.dll 1.17.1: notices secured'], models: [
      { id: 'zipformer-ko', license: 'Apache-2.0' },
    ] }] }))
    apiFake.on('POST /api/v1/voice/installs', apiFake.ok({ install_id: 'vi_x' }))
    const [service] = await fetchVoiceCatalog()
    expect(service.license).toBe('Apache-2.0')
    expect(service.models[0]).toMatchObject({ license: 'Apache-2.0', defaultEligible: true })
    expect(service.models[0]).not.toHaveProperty('requiresLicenseAck')
    expect(service.components?.[0]).toMatchObject({ componentType: 'ffmpeg', license: 'GPL-3.0-or-later', licenseUrl: null })
    expect(service.components?.[1]).toMatchObject({ licenseUrl: 'https://example.test/LICENSE' })
    expect(service).toMatchObject({ noticeKeys: ['onnxruntime_notices'], nativeNotices: ['onnxruntime.dll 1.17.1: notices secured'] })
    await startVoiceInstall({ service: service.id, model: service.models[0].id })
    expect(apiFake.requests.at(-1)?.body).toEqual({ service: 'sherpa-onnx', model: 'zipformer-ko' })
  })
})
