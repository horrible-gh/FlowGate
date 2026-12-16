import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { INSTALL_POLL_MS, resetVoiceStore } from '@/features/conversation/voice/voiceStore'
import SystemVoiceSettingsView from '@/features/settings/views/SystemVoiceSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import {
  ON_STATUS, SMALL_DEFAULT, VOICE_CATALOG, VOICE_INSTALL_JOB, VOICE_INSTALL_START, VOICE_REMOVE, VOICE_RESTART, VOICE_SET_DEFAULT,
  VOICE_SET_ENABLED, VOICE_STATUS, VOICE_TEST, catalogWire, installJobWire, modelWire, serveVoice, serviceWire, statusWire,
} from '@testkit/seed/features/settings/views/voiceReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > voice input: state and on/off, install (with progress and cancel), make default, test, delete.

const STATE = '[data-testid="voice-state"]'

async function open(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemVoiceSettingsView, {
    route: '/',
    stubs: { SettingsShell: { template: '<div><slot name="nav" /><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find(STATE).exists())
  return wrapper
}

beforeEach(resetVoiceStore)
afterEach(resetVoiceStore)

describe('before installation', () => {
  it('shows not installed, a switch that cannot be used yet, and install and enable', async () => {
    serveVoice(statusWire(), catalogWire())
    const w = await open()
    expect(w.get(STATE).text()).toBe('설치 안 됨')
    expect(w.get('[data-testid="voice-switch"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="voice-apply-go"]').text()).toBe('설치하고 켜기')
    // The first model always becomes the default (server), so there is no install-only button yet.
    expect(w.find('[data-testid="voice-install-only"]').exists()).toBe(false)
    expect(w.get('[data-testid="voice-test-out"]').text()).toContain('설치 후 사용')
  })

  it('installs, follows the progress, and reads the state again when it ends', async () => {
    const clock = fakeClock()
    serveVoice(statusWire(), catalogWire())
    const start = apiFake.on(VOICE_INSTALL_START, apiFake.ok({ install_id: 'vi_1' }))
    apiFake.on(VOICE_INSTALL_JOB, apiFake.ok(installJobWire({ step: 'downloading', received_bytes: 250_000_000, total_bytes: 500_000_000 })))
    const w = await open()
    await w.get('[data-testid="voice-apply-go"]').trigger('click')
    await settle()
    expect(start.requests.map(r => r.body)).toEqual([{ service: 'whisper.cpp', model: 'small' }])
    expect(localStorage.getItem('flowgate.voice.install')).toBe('vi_1')
    await clock.advance(INSTALL_POLL_MS)
    await waitUntil(() => expect(w.get('[data-testid="voice-install-progress"]').text()).toContain('250MB / 500MB'))
    expect(w.get(STATE).text()).toBe('설치 중')

    apiFake.on(VOICE_INSTALL_JOB, apiFake.ok(installJobWire({ step: 'complete', received_bytes: 500_000_000, total_bytes: 500_000_000, done: true })))
    serveVoice(ON_STATUS, catalogWire(['small'], 'small'))
    await clock.advance(INSTALL_POLL_MS)
    await waitUntil(() => !w.find('[data-testid="voice-install-progress"]').exists())
    await waitUntil(() => w.get(STATE).text() === '켜짐')
    expect(localStorage.getItem('flowgate.voice.install')).toBeNull()
  })

  it('shows why an installation failed', async () => {
    const clock = fakeClock()
    serveVoice(statusWire(), catalogWire())
    apiFake.on(VOICE_INSTALL_START, apiFake.ok({ install_id: 'vi_2' }))
    apiFake.on(VOICE_INSTALL_JOB, apiFake.ok(installJobWire({ install_id: 'vi_2', step: 'error', done: true, error: { code: 'voice_sha256_mismatch', message: 'x' } })))
    const w = await open()
    await w.get('[data-testid="voice-apply-go"]').trigger('click')
    await settle()
    await clock.advance(INSTALL_POLL_MS)
    await waitUntil(() => w.find('[data-testid="voice-install-error"]').exists())
    expect(w.get('[data-testid="voice-install-error"]').text()).toContain('sha256')
  })
})

describe('installed', () => {
  it('turning off asks first, then switches off for everyone', async () => {
    serveVoice(ON_STATUS, catalogWire(['small'], 'small'))
    const enabled = apiFake.on(VOICE_SET_ENABLED, apiFake.ok(statusWire({ state: 'off', default: SMALL_DEFAULT })))
    const w = await open()
    expect(w.get(STATE).text()).toBe('켜짐')
    expect(w.get('[data-testid="voice-default"]').text()).toBe('whisper.cpp · small')
    await w.get('[data-testid="voice-switch"]').setValue(false)
    await settle()
    expect(enabled.requests).toHaveLength(0)
    apiFake.on(VOICE_STATUS, apiFake.ok(statusWire({ state: 'off', default: SMALL_DEFAULT })))
    await w.get('[data-testid="voice-off-confirm-yes"]').trigger('click')
    await waitUntil(() => w.get(STATE).text() === '꺼짐')
    expect(enabled.requests.map(r => r.body)).toEqual([{ enabled: false }])
  })

  it('makes another installed model the default', async () => {
    serveVoice(ON_STATUS, catalogWire(['small', 'base'], 'small'))
    const setDefault = apiFake.on(VOICE_SET_DEFAULT, apiFake.ok(statusWire({ enabled: true, state: 'on', default: { service: 'whisper.cpp', model: 'base' } })))
    const w = await open()
    expect(w.find('[data-testid="voice-apply"]').exists()).toBe(false)
    await w.get('[data-testid="voice-model"]').setValue('base')
    expect(w.get('[data-testid="voice-apply-go"]').text()).toBe('기본으로 지정')
    await w.get('[data-testid="voice-apply-go"]').trigger('click')
    await waitUntil(() => expect(setDefault.requests).toHaveLength(1))
    expect(setDefault.requests.map(r => r.body)).toEqual([{ service: 'whisper.cpp', model: 'base' }])
  })

  it('install only installs another model and keeps the default and on/off as they were', async () => {
    const clock = fakeClock()
    serveVoice(ON_STATUS, catalogWire(['small'], 'small'))
    const start = apiFake.on(VOICE_INSTALL_START, apiFake.ok({ install_id: 'vi_only' }))
    const setDefault = apiFake.on(VOICE_SET_DEFAULT, apiFake.ok(ON_STATUS))
    const enabled = apiFake.on(VOICE_SET_ENABLED, apiFake.ok(ON_STATUS))
    const w = await open()
    await w.get('[data-testid="voice-model"]').setValue('base')
    expect(w.get('[data-testid="voice-apply-go"]').text()).toBe('설치하고 기본으로')
    expect(w.get('[data-testid="voice-install-only"]').text()).toBe('설치만')
    await w.get('[data-testid="voice-install-only"]').trigger('click')
    await settle()
    expect(start.requests.map(r => r.body)).toEqual([{ service: 'whisper.cpp', model: 'base' }])

    apiFake.on(VOICE_INSTALL_JOB, apiFake.ok(installJobWire({ install_id: 'vi_only', model: 'base', step: 'complete', received_bytes: 1, total_bytes: 1, done: true })))
    apiFake.on(VOICE_CATALOG, apiFake.ok(catalogWire(['small', 'base'], 'small')))
    await clock.advance(INSTALL_POLL_MS)
    await waitUntil(() => w.find('[data-model="whisper.cpp/base"]').exists())
    await settle()
    expect(setDefault.requests).toHaveLength(0)
    expect(enabled.requests).toHaveLength(0)
    expect(w.get(STATE).text()).toBe('켜짐')
    expect(w.get('[data-testid="voice-default"]').text()).toBe('whisper.cpp · small')
    // Installed now: try it, then make it the default when ready.
    expect(w.find('[data-testid="voice-install-only"]').exists()).toBe(false)
    expect(w.get('[data-testid="voice-apply-go"]').text()).toBe('기본으로 지정')
  })

  it('deleting the last model of the service says the program goes too, and the default turns voice off', async () => {
    serveVoice(ON_STATUS, catalogWire(['small'], 'small'))
    const remove = apiFake.on(VOICE_REMOVE, apiFake.ok({ service_removed: true, voice_disabled: true }))
    const w = await open()
    await w.get('[data-testid="voice-remove"]').trigger('click')
    const confirm = w.get('[data-testid="voice-remove-confirm"]').text()
    expect(confirm).toContain('서비스 프로그램도 함께 지웁니다')
    expect(confirm).toContain('음성 입력이 꺼집니다')
    apiFake.on(VOICE_STATUS, apiFake.ok(statusWire({ state: 'not_installed' })))
    apiFake.on(VOICE_CATALOG, apiFake.ok(catalogWire()))
    await w.get('[data-testid="voice-remove-yes"]').trigger('click')
    await waitUntil(() => w.find('[data-testid="voice-removed"]').exists())
    expect(remove.requests.map(r => r.path)).toEqual(['/api/v1/voice/services/whisper.cpp/models/small'])
    expect(w.get('[data-testid="voice-removed"]').text()).toContain('음성 입력이 꺼졌습니다')
  })

  it('offers restart when the voice module does not answer', async () => {
    serveVoice(statusWire({ state: 'error', default: SMALL_DEFAULT, error: { code: 'voice_module_unavailable', message: 'x' } }), catalogWire(['small'], 'small'))
    const restart = apiFake.on(VOICE_RESTART, apiFake.ok(ON_STATUS))
    const w = await open()
    expect(w.get('[data-testid="voice-status-error"]').text()).toBe('음성 모듈이 응답하지 않습니다.')
    apiFake.on(VOICE_STATUS, apiFake.ok(ON_STATUS))
    await w.get('[data-testid="voice-restart"]').trigger('click')
    await waitUntil(() => w.get(STATE).text() === '켜짐')
    expect(restart.requests).toHaveLength(1)
  })
})

describe('retired SenseVoice', () => {
  const RETIRED = { service: 'sherpa-onnx', model: 'sensevoice-small-int8', name: 'SenseVoiceSmall int8', installed: true, was_default: true }

  it('shows a leftover install or stored default as no longer supported, never as a choice', async () => {
    serveVoice(statusWire({ retired: [RETIRED] }), { services: [serviceWire('sherpa-onnx', [modelWire('zipformer-en-20m')], { license: 'Apache-2.0' })] })
    const w = await open()
    expect(w.get('[data-testid="voice-retired"]').text()).toContain('SenseVoiceSmall int8')
    expect(w.get('[data-testid="voice-retired"]').text()).toContain('지원 종료')
    expect(w.findAll('[data-testid="voice-model"] option').map((o) => o.attributes('value'))).toEqual(['zipformer-en-20m'])
    expect(w.text()).not.toContain('FunASR')
    expect(w.find('[data-testid="voice-license-notice"] input').exists()).toBe(false)
  })

  it('shows nothing retired in the normal case', async () => {
    serveVoice(statusWire(), catalogWire())
    const w = await open()
    expect(w.find('[data-testid="voice-retired"]').exists()).toBe(false)
  })
})

describe('test upload', () => {
  it('uploads user audio to a Korean model without a bundled sample', async () => {
    serveVoice(statusWire(), { services: [serviceWire('vosk', [modelWire('small-ko', { installed: true })])] })
    const transcribe = apiFake.on(VOICE_TEST, apiFake.ok({ text: '사용자 음성', elapsed_ms: 100 }))
    const w = await open()
    const file = new File(['user-audio'], 'my-recording.wav', { type: 'audio/wav' })
    const input = w.get('[data-testid="voice-test-upload"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await waitUntil(() => w.get('[data-testid="voice-test-out"]').text().includes('사용자 음성'))
    const [sent] = transcribe.requests.map(r => r.body as { file: File; service: string; model: string })
    expect(sent.file.name).toBe(file.name)
    expect({ service: sent.service, model: sent.model }).toEqual({ service: 'vosk', model: 'small-ko' })
    expect(w.get('[data-testid="voice-test-out"]').text()).toContain('사용자 음성')
  })
})
