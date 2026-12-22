// Voice input requests for media and settings: transcription, voice messages (the audio id on a turn), live input
// (the stream and its PCM chunks), the browser's recording formats and the person's voice settings in use.
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { CATALOG } from '@testkit/seed/features/conversation/voiceCatalogFixture'
import { postTurn, toTurn } from '@/features/conversation/turnsApi'
import {
  fetchVoiceCatalog, openVoiceStream, saveVoicePrefs, sendVoiceChunk, toVoicePrefs, transcribeAudio, uploadMessageAudio,
} from '@/features/conversation/voice/api'
import { downsampleToPcm16, pcmBytes, pickRecorderType, recordingFilename } from '@/features/conversation/voice/recorder'
import { effectiveSelection, realtimeActive } from '@/features/conversation/voice/voiceStore'
import { formatBytes, voiceErrorKey } from '@/features/conversation/voice/messages'

const posts = () => apiFake.requests.filter((request) => request.method === 'POST')
const formOf = (body: unknown) => body as Record<string, FormDataEntryValue>

describe('transcription and voice messages', () => {
  it('sends the recording as multipart `file` and no model (the server resolves the person\'s choice)', async () => {
    apiFake.on('POST /api/v1/voice/transcriptions', apiFake.ok({ ok: true, text: '안녕하세요', elapsed_ms: 1234, service: 'whisper.cpp', model: 'small' }))
    const blob = new Blob(['x'], { type: 'audio/webm' })
    const result = await transcribeAudio(blob, 'recording.webm')
    expect(posts()[0].path).toBe('/api/v1/voice/transcriptions')
    const form = formOf(posts()[0].body)
    expect((form.file as File).name).toBe('recording.webm')
    expect('service' in form).toBe(false)
    expect(posts()[0].query).toEqual({})
    expect(result).toEqual({ text: '안녕하세요', elapsedMs: 1234, service: 'whisper.cpp', model: 'small' })
  })

  it('sends a paired service and model when given', async () => {
    apiFake.on('POST /api/v1/voice/transcriptions', apiFake.ok({ text: 'x' }))
    await transcribeAudio(new Blob(['x']), 'recording.m4a', { service: 'sherpa-onnx', model: 'zipformer-en-20m' })
    const form = formOf(posts()[0].body)
    expect([form.service, form.model]).toEqual(['sherpa-onnx', 'zipformer-en-20m'])
  })

  it('sends the Flow the text goes to as the query `flow_id`', async () => {
    apiFake.on('POST /api/v1/voice/transcriptions', apiFake.ok({ text: 'x' }))
    await transcribeAudio(new Blob(['x']), 'recording.webm', null, 'p.m.0001')
    expect(posts()[0].path).toBe('/api/v1/voice/transcriptions')
    expect(posts()[0].query).toEqual({ flow_id: 'p.m.0001' })
  })

  it('uploads a voice message to the Flow and returns the audio with its transcript', async () => {
    const audio = { audio_id: `aud_${'a'.repeat(32)}`, media_type: 'audio/mp4', size: 9, text: '회의 정리', url: '/flowgate/api/v1/flows/p.m.0001/message-audio/aud_x/content' }
    apiFake.on('POST /api/v1/flows/:id/message-audio', apiFake.ok({ ok: true, audio, elapsed_ms: 800 }))
    const result = await uploadMessageAudio('p.m.0001', new Blob(['x']), 'recording.webm')
    expect(posts()[0].path).toBe('/api/v1/flows/p.m.0001/message-audio')
    expect(result).toEqual({ audio: { audioId: audio.audio_id, mediaType: 'audio/mp4', size: 9, text: '회의 정리', url: audio.url }, elapsedMs: 800 })
  })

  it('a turn carries `audio_id` when sent and `audio` when read', async () => {
    apiFake.on('POST /api/v1/documents/:id/conversation/turn', apiFake.ok({ turn: null, head_seq: 3 }))
    await postTurn('p.m.0001.0002-CH', { body: '회의 정리', idempotencyKey: 'k', basedOnSeq: 2, audioId: 'aud_1' })
    expect(posts()[0].body).toEqual({ body: '회의 정리', idempotency_key: 'k', based_on_seq: 2, audio_id: 'aud_1' })
    const turn = toTurn({ seq: 3, speaker: 'user', body: '회의 정리', audio: { audio_id: 'aud_1', media_type: 'audio/mp4', size: 5, text: '회의 정리', url: '/u' } } as never)
    expect(turn.audio).toEqual({ audioId: 'aud_1', mediaType: 'audio/mp4', size: 5, text: '회의 정리', url: '/u' })
    expect(toTurn({ seq: 4, speaker: 'user', body: 'x', audio: null } as never).audio).toBeUndefined()
  })

  it('a text-only turn sends no audio_id', async () => {
    apiFake.on('POST /api/v1/documents/:id/conversation/turn', apiFake.ok({ turn: null, head_seq: 3 }))
    await postTurn('c', { body: 'x', idempotencyKey: 'k', basedOnSeq: 0 })
    expect(posts()[0].body).not.toHaveProperty('audio_id')
  })
})

describe('live input', () => {
  it('opens a stream and posts raw PCM chunks in order, the last one with final=true', async () => {
    apiFake.on('POST /api/v1/voice/streams', apiFake.ok({ ok: true, stream_id: 'vs_1', sample_rate: 16000, channels: 1, format: 'pcm_s16le', max_seconds: 120, service: 'sherpa-onnx', model: 'zipformer-en-20m' }))
    expect(await openVoiceStream()).toMatchObject({ streamId: 'vs_1', sampleRate: 16000 })
    expect(apiFake.sequence()).toEqual(['POST /api/v1/voice/streams'])
    expect(posts()[0].body).toEqual({})
    apiFake.on('POST /api/v1/voice/streams/:id/chunks', apiFake.ok({ text: 'hello', final: true, next_chunk: 3, elapsed_ms: 10 }))
    expect(await sendVoiceChunk('vs_1', 2, new Blob([]), true)).toEqual({ text: 'hello', final: true, nextChunk: 3, elapsedMs: 10 })
    const chunk = apiFake.requests.at(-1)!
    expect(chunk.path).toBe('/api/v1/voice/streams/vs_1/chunks')
    expect(chunk.query).toEqual({ index: '2', final: 'true' })
  })

  it('converts 48 kHz float samples to 16 kHz little-endian PCM16', () => {
    const input = new Float32Array(48).fill(0.5)
    const out = downsampleToPcm16(input, 48000)
    expect(out.length).toBe(16)
    expect(out[0]).toBe(Math.round(0.5 * 0x7fff))
    expect(Array.from(downsampleToPcm16(new Float32Array([-1, 2]), 16000))).toEqual([-32768, 32767])
    expect(Array.from(pcmBytes(new Int16Array([1, -2])))).toEqual([1, 0, 0xfe, 0xff])
  })
})

describe('recording formats and the model in use', () => {
  it('prefers webm/opus, falls back to mp4 (Safari), and names the file for the server', () => {
    expect(pickRecorderType((t) => t.startsWith('audio/webm'))).toBe('audio/webm;codecs=opus')
    expect(pickRecorderType((t) => t === 'audio/mp4')).toBe('audio/mp4')
    expect(pickRecorderType(() => false)).toBe('')
    expect(recordingFilename('audio/webm;codecs=opus')).toBe('recording.webm')
    expect(recordingFilename('audio/mp4')).toBe('recording.m4a')
  })

  it('reads the four voice fields and saves service and model together', async () => {
    expect(toVoicePrefs({ settings: { voice_action: 'audio', voice_service: 'whisper.cpp', voice_model: 'small', voice_realtime: true } }))
      .toEqual({ action: 'audio', service: 'whisper.cpp', model: 'small', realtime: true })
    expect(toVoicePrefs({ settings: {} })).toEqual({ action: 'text', service: '', model: '', realtime: false })
    apiFake.on('PATCH /api/v1/me/ui-settings', apiFake.ok({ settings: { voice_service: 'whisper.cpp', voice_model: 'small' } }))
    await saveVoicePrefs({ service: 'whisper.cpp', model: 'small', realtime: false })
    expect(apiFake.requests.at(-1)?.body).toEqual({ voice_service: 'whisper.cpp', voice_model: 'small', voice_realtime: false })
  })

  it('uses the person\'s installed pick, else the administrator default', async () => {
    apiFake.on('GET /api/v1/voice/catalog', apiFake.ok(CATALOG))
    const catalog = await fetchVoiceCatalog()
    const status = { enabled: true, state: 'on' as const, defaultSelection: { service: 'whisper.cpp', model: 'small' }, error: null, canManage: false, retired: [] }
    const prefs = { action: 'text' as const, service: 'sherpa-onnx', model: 'zipformer-en-20m', realtime: true }
    expect(effectiveSelection(prefs, status, catalog)).toEqual({ service: 'sherpa-onnx', model: 'zipformer-en-20m' })
    // A deleted (or never installed) personal pick falls back to the default.
    expect(effectiveSelection({ ...prefs, service: 'whisper.cpp', model: 'base' }, status, catalog)).toEqual({ service: 'whisper.cpp', model: 'small' })
    expect(realtimeActive(prefs, catalog[1].models[0])).toBe(true)
    expect(realtimeActive({ ...prefs, action: 'audio' }, catalog[1].models[0])).toBe(false)
    expect(realtimeActive(prefs, catalog[0].models[0])).toBe(false)
  })

  it('formats sizes and falls back to the generic error text for an unknown code', () => {
    expect(formatBytes(487601967)).toBe('488MB')
    expect(formatBytes(1533763059)).toBe('1.5GB')
    expect(voiceErrorKey('voice_disk_full', () => true)).toBe('gui.voice.errors.voice_disk_full')
    expect(voiceErrorKey('something_new', () => false)).toBe('gui.voice.errors.failed')
  })
})
