// General settings server: the system_settings rows and the storage-root answer as the real routes answer them, with switches for each way a save can go wrong.
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

type Row = { value: string; type: string }

export interface GeneralServer {
  rows: Record<string, Row>
  root: unknown
  /** Answer the Root read with this status. */
  failRoot: number
  /** Answer the settings read with this status. */
  failSettingsGet: number
  /** The store fails on the second key of a Scratch pair: the transaction rolls both back (500). */
  failSecondWrite: boolean
  /** Answer the PATCH without `updated` (a response the screen cannot confirm). */
  dropUpdated: boolean
  /** Store something other than what was sent (a re-read that disagrees). */
  storeOther: Record<string, string> | null
  /** Answer `updated` with these values instead of the stored ones (the server's own correction). */
  answerOther: Record<string, string> | null
  /** The next PATCH is applied at once but its answer waits for `release`. */
  holdNextPatch: () => { release: () => void }
  stored: (key: string) => string | undefined
}

const ALLOW = new Set(['storage_root', 'log_level', 'ai_repeat_count_max', 'ai_title_provider', 'attach_upload_max_mb', 'scratch_ttl_value', 'scratch_ttl_unit', 'source_mode', 'flow_work_dir', 'test_image_format'])
/** What a blank or missing flow_work_dir means; GET answers it in place of a blank stored value. */
export const FLOW_WORK_DIR_DEFAULT = '${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work'
const MINUTES: Record<string, bigint> = { minute: 1n, hour: 60n, day: 1440n }

export function serveGeneral(): GeneralServer {
  let held: { hold: Hold; answer?: Reply } | null = null
  const server: GeneralServer = {
    rows: {
      ai_repeat_count_max: { value: '10', type: 'integer' },
      ai_title_provider: { value: 'executor', type: 'string' },
      attach_upload_max_mb: { value: '20', type: 'integer' },
      // Never saved: stored blank, so GET answers the default.
      flow_work_dir: { value: '', type: 'string' },
      log_level: { value: 'INFO', type: 'string' },
      scratch_ttl_unit: { value: 'day', type: 'string' },
      scratch_ttl_value: { value: '7', type: 'integer' },
      source_mode: { value: 'remote', type: 'string' },
      storage_root: { value: '/data/stored-root', type: 'string' },
      test_image_format: { value: 'png256_webp', type: 'string' },
      // Rows an older server stored for the removed verification system setting (ignored).
      verify_max_runs: { value: '3', type: 'integer' },
      verify_run_timeout_sec: { value: '180', type: 'integer' },
    },
    root: { project_id: null, configured_value: '/data/stored-root', project_override: null, effective_value: '/env/flowgate', effective_source: 'env', env_override: true },
    failRoot: 0,
    failSettingsGet: 0,
    failSecondWrite: false,
    dropUpdated: false,
    storeOther: null,
    answerOther: null,
    holdNextPatch() {
      const hold = apiFake.hold()
      const slot: { hold: Hold; answer?: Reply } = { hold }
      held = slot
      return { release: () => hold.release(slot.answer!) }
    },
    stored: (key) => server.rows[key]?.value,
  }

  const row = (key: string) => ({ setting_key: key, setting_value: server.rows[key].value, value_type: server.rows[key].type })
  // GET applies the effective default (service._apply_effective_defaults); the PATCH answer carries the stored value.
  const effectiveRow = (key: string) => {
    const r = row(key)
    return key === 'flow_work_dir' && !r.setting_value.trim() ? { ...r, setting_value: FLOW_WORK_DIR_DEFAULT } : r
  }

  function patch(request: RecordedRequest): Reply {
    const updates = { ...((request.body as { updates?: Record<string, string> } | null)?.updates ?? {}) }
    const bad = Object.keys(updates).filter((k) => !ALLOW.has(k))
    if (bad.length) return httpError(422, { detail: `Disallowed setting key(s): ${bad.join(', ')}` })
    if ('test_image_format' in updates && !['png256_webp', 'webp', 'png256', 'original'].includes(updates.test_image_format)) {
      return httpError(422, { detail: 'test_image_format must be one of: png256_webp, webp, png256, original' })
    }
    if ('attach_upload_max_mb' in updates) {
      // The server corrects instead of refusing and stores a whole number: any number over 100 → 100 (100.5 too),
      // not a number, 0 and below, or a fraction within 1~100 → 1.
      const v = String(updates.attach_upload_max_mb).trim()
      const n = /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$/.test(v) ? Number(v) : NaN
      updates.attach_upload_max_mb = n > 100 ? '100' : n >= 1 && Number.isInteger(n) ? String(n) : '1'
    }
    if ('scratch_ttl_value' in updates || 'scratch_ttl_unit' in updates) {
      const value = updates.scratch_ttl_value ?? server.rows.scratch_ttl_value.value
      const unit = updates.scratch_ttl_unit ?? server.rows.scratch_ttl_unit.value
      if (!/^[1-9][0-9]*$/.test(value)) return httpError(422, { detail: 'scratch_ttl_value must be a positive integer (minimum 1 minute)' })
      if (!(unit in MINUTES)) return httpError(422, { detail: 'scratch_ttl_unit must be one of: minute, hour, day' })
      if (BigInt(value) * MINUTES[unit] > 999999999n * 1440n + 1439n) return httpError(422, { detail: 'scratch_ttl_value is too large' })
      if (server.failSecondWrite) return httpError(500, { detail: 'Internal Server Error' }) // both keys rolled back
    }
    for (const [key, value] of Object.entries(updates)) {
      server.rows[key] = { value: server.storeOther?.[key] ?? value, type: server.rows[key]?.type ?? 'string' }
    }
    if (server.dropUpdated) return apiFake.ok({ ok: true })
    return apiFake.ok({ updated: Object.keys(updates).map((key) => ({ ...row(key), setting_value: server.answerOther?.[key] ?? updates[key] })) })
  }

  apiFake.on('GET /api/v1/system/storage-root', () =>
    server.failRoot ? httpError(server.failRoot, { detail: server.failRoot === 403 ? 'Forbidden' : 'boom' }) : apiFake.ok(server.root))
  apiFake.on('GET /api/v1/system/settings', () =>
    server.failSettingsGet
      ? httpError(server.failSettingsGet, { detail: 'boom' })
      : apiFake.ok({ settings: Object.keys(server.rows).sort().map(effectiveRow) }))
  apiFake.on('PATCH /api/v1/system/settings', (request) => {
    const answer = patch(request)
    if (!held) return answer
    const slot = held
    held = null
    slot.answer = answer
    return slot.hold.reply
  })
  return server
}
