// Voice settings replies: the bodies the server sends for voice status, catalog and install jobs, and the routes that serve them.
import { apiFake } from '@testkit/network/apiFake'

export const VOICE_STATUS = 'GET /api/v1/voice/status'
export const VOICE_CATALOG = 'GET /api/v1/voice/catalog'
export const VOICE_PREFS = 'GET /api/v1/me/ui-settings'
export const VOICE_INSTALL_START = 'POST /api/v1/voice/installs'
export const VOICE_INSTALL_JOB = 'GET /api/v1/voice/installs/:id'
export const VOICE_SET_DEFAULT = 'PUT /api/v1/voice/default'
export const VOICE_SET_ENABLED = 'PUT /api/v1/voice/enabled'
export const VOICE_RESTART = 'POST /api/v1/voice/restart'
export const VOICE_REMOVE = 'DELETE /api/v1/voice/services/:service/models/:model'
export const VOICE_TEST = 'POST /api/v1/voice/test'

export const SMALL_DEFAULT = { service: 'whisper.cpp', model: 'small' }

export function modelWire(id: string, extra: Record<string, unknown> = {}) {
  return { id, name: id, size_bytes: 487_601_967, installed: false, realtime: false, is_default: false, languages: [], gpu_required: false, ...extra }
}

export function serviceWire(id: string, models: unknown[], extra: Record<string, unknown> = {}) {
  return { id, name: id, version: '1.8.2', license: 'MIT', models, ...extra }
}

/** The whisper.cpp catalog with `small` and `base`; `installed` lists the installed ones and `defaultId` the default. */
export function catalogWire(installed: string[] = [], defaultId: string | null = null) {
  const models = ['small', 'base'].map((id) => modelWire(id, { installed: installed.includes(id), is_default: id === defaultId }))
  return { services: [serviceWire('whisper.cpp', models)] }
}

export function statusWire(extra: Record<string, unknown> = {}) {
  return { enabled: false, state: 'not_installed', default: null, error: null, can_manage: true, retired: [], ...extra }
}

export const ON_STATUS = statusWire({ enabled: true, state: 'on', default: SMALL_DEFAULT })

export function installJobWire(fields: Record<string, unknown> = {}) {
  return { install_id: 'vi_1', service: 'whisper.cpp', model: 'small', step: 'queued', received_bytes: 0, total_bytes: 0, done: false, error: null, ...fields }
}

/** Serve the three reads every voice screen starts with: status, catalog and the person's own settings. */
export function serveVoice(status: unknown = statusWire(), catalog: unknown = catalogWire()) {
  return {
    status: apiFake.on(VOICE_STATUS, apiFake.ok(status)),
    catalog: apiFake.on(VOICE_CATALOG, apiFake.ok(catalog)),
    prefs: apiFake.on(VOICE_PREFS, apiFake.ok({ settings: {} })),
  }
}
