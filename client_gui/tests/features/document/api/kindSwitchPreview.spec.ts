import { describe, expect, it } from 'vitest'
import { kindSwitchOriginRead, kindSwitchPreviewRead, toKindSwitchPreview } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'

// The switch judgement read: GET /api/v1/documents/{doc_id} with include=root_conversion gives the server's judgement
// (number swap, succession or refused, the new or expected number, the child count), the converted_from link, and the
// live root. The origin read takes the converted_from link alone.

const FLOW = 'test2.default.0052'
const ROOT_R = `${FLOW}.0001-R`
const ROOT_B = `${FLOW}.0001-B`
const DOCUMENT = '/api/v1/documents/:doc_id'

const row = (extra: Record<string, unknown> = {}) => ({
  doc_id: ROOT_R, project_id: 'test2', group_id: FLOW, type_code: 'R', seq: 1, title: '요구사항', status: 'draft',
  group_disposed: false, superseded_by: null, converted_from: null, converted_to: null, live_root_doc_id: ROOT_R, ...extra,
})

describe('kindSwitchPreviewRead', () => {
  it('asks for include=root_conversion and reads a succession', async () => {
    const route = apiFake.on(`GET ${DOCUMENT}`, apiFake.ok(row({
      root_conversion: {
        target_type: 'B', decision: 'succession', mode: 'succession', refusal: null, new_doc_id: ROOT_B, new_doc_exact: true,
        child_count: 3, chained: false, live_root_doc_id: null, read_at: '2026-10-16T10:04:50.007+09:00',
      },
    })))
    const read = await kindSwitchPreviewRead(ROOT_R)
    expect(route.requests[0]!.path).toBe(`/api/v1/documents/${encodeURIComponent(ROOT_R)}`)
    expect(route.requests[0]!.query).toEqual({ include: 'root_conversion' })
    expect(read.record).toMatchObject({ docId: ROOT_R, typeCode: 'R' })
    expect(read.groupDisposed).toBe(false)
    expect(read.conversion).toEqual({
      targetType: 'B', decision: 'succession', mode: 'succession', refusal: null, newDocId: ROOT_B, newDocExact: true,
      childCount: 3, chained: false, liveRootDocId: null,
    })
    expect(read.convertedFrom).toBeNull()
    expect(read.liveRootDocId).toBe(ROOT_R)
  })
})

describe('toKindSwitchPreview', () => {
  it('reads an expected number and the converted_from link', () => {
    const read = toKindSwitchPreview(row({
      doc_id: ROOT_B, type_code: 'B', live_root_doc_id: ROOT_B,
      converted_from: { doc_id: ROOT_R, mode: 'succession', at: '2026-10-16T10:06:30+09:00', by: 'u_hong', children: 3 },
      root_conversion: { target_type: 'R', decision: 'succession', mode: 'succession', refusal: null,
        new_doc_id: `${FLOW}.0005-R`, new_doc_exact: false, child_count: 0, chained: true, live_root_doc_id: null },
    }))
    expect(read.conversion).toMatchObject({ newDocId: `${FLOW}.0005-R`, newDocExact: false, chained: true, childCount: 0 })
    expect(read.convertedFrom).toEqual({ docId: ROOT_R, at: '2026-10-16T10:06:30+09:00', by: 'u_hong' })
  })

  it('reads a refusal with its items', () => {
    const read = toKindSwitchPreview(row({
      superseded_by: ROOT_B, live_root_doc_id: ROOT_B,
      root_conversion: { target_type: 'B', decision: 'refused', mode: null,
        refusal: { code: 'root_superseded', live_root_doc_id: ROOT_B }, new_doc_id: null, new_doc_exact: false,
        child_count: 3, chained: false, live_root_doc_id: ROOT_B },
    }))
    expect(read.conversion).toMatchObject({ decision: 'refused', mode: null, newDocId: null, liveRootDocId: ROOT_B })
    expect(read.conversion?.refusal).toEqual({ code: 'root_superseded', reason: null, mode: null, targetDocId: null, liveRootDocId: ROOT_B })
    const unreadable = toKindSwitchPreview(row({ root_conversion: { target_type: 'B', decision: 'refused', mode: 'succession',
      refusal: { code: 'root_body_unreadable', reason: 'file_not_found', mode: 'succession' } } }))
    expect(unreadable.conversion?.refusal).toEqual({ code: 'root_body_unreadable', reason: 'file_not_found', mode: 'succession', targetDocId: null, liveRootDocId: null })
  })

  it('no judgement (an older server, a non-root, a failed judgement) is null', () => {
    expect(toKindSwitchPreview(row()).conversion).toBeNull()
    expect(toKindSwitchPreview(row({ root_conversion: null })).conversion).toBeNull()
    expect(toKindSwitchPreview(row({ root_conversion: { decision: 'unknown' } })).conversion).toBeNull()
  })
})

describe('kindSwitchOriginRead', () => {
  it('reads the converted_from link alone, without the judgement', async () => {
    const route = apiFake.on(`GET ${DOCUMENT}`,
      apiFake.ok(row({ doc_id: ROOT_B, type_code: 'B', converted_from: { doc_id: ROOT_R, mode: 'succession', at: null, by: 'u_hong', children: 3 } })),
      apiFake.ok(row()),
    )
    expect(await kindSwitchOriginRead(ROOT_B)).toEqual({ docId: ROOT_R, at: null, by: 'u_hong' })
    expect(route.requests[0]!.path).toBe(`/api/v1/documents/${encodeURIComponent(ROOT_B)}`)
    expect(route.requests[0]!.query).toEqual({})
    expect(await kindSwitchOriginRead(ROOT_R)).toBeNull()
  })
})
