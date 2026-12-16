import { describe, expect, it, vi } from 'vitest'
import { SettingsRequestError } from '@/features/settings/api'
import { useChangeFlow } from '@/features/settings/components/useChangeFlow'
import type { ChangeAnswer, ChangeImpactRow, ChangeMode } from '@/features/settings/types'
import { settle } from '@testkit/time/settle'

const ROW: ChangeImpactRow = { user_id: 'u2', project_id: 'p1', before: 'role_reviewer', after: 'role_developer', gained: ['project.document.update'], lost: ['project.document.approve'] }

function request(impact: ChangeImpactRow[], result: unknown = { ok: true }) {
  return vi.fn(async (mode: ChangeMode): Promise<ChangeAnswer<unknown>> =>
    'preview' in mode ? { revision: 7, impact } : { revision: 8, result })
}

describe('useChangeFlow', () => {
  it('applies immediately when the preview has no impact', async () => {
    const flow = useChangeFlow()
    const send = request([], 'done')
    expect(await flow.run({ title: 't', request: send })).toEqual({ result: 'done' })
    expect(send.mock.calls).toEqual([[{ preview: true }], [{ revision: 7 }]])
    expect(flow.dialog.value).toBeNull()
    expect(flow.busy.value).toBe(false)
  })
  it('shows the impact and waits for confirmation before applying', async () => {
    const flow = useChangeFlow()
    const send = request([ROW], 'saved')
    const pending = flow.run({ title: 'access change', request: send })
    await settle()
    expect(flow.dialog.value).toMatchObject({ title: 'access change', impact: [ROW], revision: 7 })
    expect(send.mock.calls).toEqual([[{ preview: true }]])
    await flow.confirm()
    expect(await pending).toEqual({ result: 'saved' })
    expect(flow.dialog.value).toBeNull()
  })
  it('can require confirmation when the preview has no impact', async () => {
    const flow = useChangeFlow()
    const send = request([])
    const pending = flow.run({ title: 't', request: send, confirmEmpty: true })
    await settle()
    expect(flow.dialog.value?.impact).toEqual([])
    flow.cancel()
    expect(await pending).toBeNull()
    expect(send.mock.calls).toEqual([[{ preview: true }]])
  })
  it('cancel closes an impact dialog without applying', async () => {
    const flow = useChangeFlow()
    const send = request([ROW])
    const pending = flow.run({ title: 't', request: send })
    await settle()
    flow.cancel()
    expect(await pending).toBeNull()
    expect(flow.dialog.value).toBeNull()
    expect(send.mock.calls).toEqual([[{ preview: true }]])
  })
  it('refreshes the preview after an apply revision conflict and waits for new confirmation', async () => {
    const flow = useChangeFlow()
    let previews = 0
    const send = vi.fn(async (mode: ChangeMode): Promise<ChangeAnswer<unknown>> => {
      if ('preview' in mode) { previews += 1; return { revision: previews === 1 ? 7 : 9, impact: previews === 1 ? [ROW] : [ROW, { ...ROW, user_id: 'u3' }] } }
      if (mode.revision === 7) throw new SettingsRequestError('conflict', 'revision_conflict', 409)
      return { revision: 10, result: 'saved' }
    })
    const pending = flow.run({ title: 't', request: send })
    await settle()
    await flow.confirm()
    expect(flow.dialog.value).toMatchObject({ refreshed: true, revision: 9, impact: [ROW, { ...ROW, user_id: 'u3' }], error: null })
    expect(send.mock.calls.filter(([mode]) => !('preview' in mode))).toEqual([[{ revision: 7 }]])
    await flow.confirm()
    expect(await pending).toEqual({ result: 'saved' })
    expect(send.mock.calls.at(-1)).toEqual([{ revision: 9 }])
  })
  it('shows a fresh impact when an immediate apply conflicts', async () => {
    const flow = useChangeFlow()
    let previews = 0
    const send = vi.fn(async (mode: ChangeMode): Promise<ChangeAnswer<unknown>> => {
      if ('preview' in mode) { previews += 1; return { revision: 7 + previews, impact: previews === 1 ? [] : [ROW] } }
      if (mode.revision === 8) throw new SettingsRequestError('conflict', 'revision_conflict', 409)
      return { revision: 11, result: 'saved' }
    })
    const pending = flow.run({ title: 't', request: send })
    await settle()
    expect(flow.dialog.value).toMatchObject({ refreshed: true, impact: [ROW] })
    await flow.confirm()
    expect(await pending).toEqual({ result: 'saved' })
  })
  it('keeps last project admin refusal in the dialog until cancellation', async () => {
    const flow = useChangeFlow()
    const send = vi.fn(async (mode: ChangeMode): Promise<ChangeAnswer<unknown>> => {
      if ('preview' in mode) return { revision: 7, impact: [ROW] }
      throw new SettingsRequestError('ë§ì§ë§ íë¡ì í¸ ê´ë¦¬ìë ë¹¼ê±°ë ë®ì¶ ì ììµëë¤.', 'last_project_admin', 409)
    })
    const pending = flow.run({ title: 't', request: send })
    await settle()
    await flow.confirm()
    expect(flow.dialog.value).toMatchObject({ error: 'ë§ì§ë§ íë¡ì í¸ ê´ë¦¬ìë ë¹¼ê±°ë ë®ì¶ ì ììµëë¤.', errorCode: 'last_project_admin', revision: 7 })
    flow.cancel()
    expect(await pending).toBeNull()
  })
  it('sends a refused preview to onError without opening a dialog', async () => {
    const onError = vi.fn()
    const flow = useChangeFlow(onError)
    const send = vi.fn(async () => { throw new SettingsRequestError('ê¶íì´ ììµëë¤.', 'forbidden', 403) })
    expect(await flow.run({ title: 't', request: send })).toBeNull()
    expect(onError).toHaveBeenCalledWith('ê¶íì´ ììµëë¤.')
    expect(flow.dialog.value).toBeNull()
    expect(flow.busy.value).toBe(false)
  })
})
