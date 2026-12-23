// A refused confirmation names the rule, the blocked card and where a card may go. The refusal is an answer from the
// revision-adoption read; the run control reads the run again and sends nothing.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { settle } from '@testkit/time/settle'
import { checkFlowRevisionAdoption, fetchCurrentFlowRun, startFlowRun, stopFlowRun, resumeFlowRun } from '@/features/project/flowRunApi'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { createFlowRunControl, createFlowRunState, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { runErrorText } from '@/features/designer/shell/runFailureToast'

// The card #2 was drawn while #3 waited; #3 ran; the run command then refuses the adoption.
const anchorParams = {
  actor: 'human', node_keys: ['gn_a'], attachable_node_keys: ['gn_c'],
  attachable_cards: [{ card_no: 3, label: 'C', node_key: 'gn_c', ref: '#3' }, { ref: '<b>' }, { ref: '#3' }],
  blocked: [{ card_no: 2, node_key: 'gn_a', started_next_node_keys: ['gn_c'], new_target_node_keys: ['gn_n'] }],
  flow_id: 'f', run_id: 'run', hint: 'Attach the new card to one of attachable_cards (send it as `after`).',
}
const words = (e: any) => runErrorText(e, (k, v) => v ? i18n.global.t(k, v) : i18n.global.t(k), k => i18n.global.te(k),
  (k) => ({ gn_a: 'A 둘째 카드' } as Record<string, string>)[k] ?? null)

async function refuse(code: string, params: unknown) {
  signedIn()
  apiFake.on('GET /api/v1/flows/:flow/runs/revision-adoption', apiFake.ok({ adoptable: false, error: { status: 409, code, message: 'SERVER_MESSAGE', params } }))
  apiFake.on('GET /api/v1/flows/:flow/runs/current', apiFake.ok({ run: { run_id: 'run', flow_id: 'f', revision_no: 1, status: 'idle', open_node_keys: [], idle_reason: 'completed' } }))
  const source = createServerFlowGraphSource({
    loadFlowCanvas: vi.fn(), saveFlowCanvasLayout: vi.fn(),
    loadFlowRun: fetchCurrentFlowRun, startFlowRun, stopFlowRun, resumeFlowRun, checkFlowRevisionAdoption,
  })
  const states = reactive<Record<string, FlowRunState>>({ f: { ...createFlowRunState(), readState: 'read', run: { runId: 'run', status: 'idle', openNodeKeys: [] } } })
  const prepare = vi.fn(() => true)
  const ctl = createFlowRunControl({ source, projectId: () => 'p', isOpen: () => true, prepare, refresh: vi.fn() }, states)
  expect(await ctl.run('f', 'all')).toBe(false)
  await settle(2)
  expect(prepare).not.toHaveBeenCalled()
  expect(apiFake.requests.filter((request) => request.method !== 'GET')).toEqual([])
  return states.f.error!
}

registerAppMessages(i18n)
beforeEach(() => { i18n.global.locale.value = 'ko' })

describe('a refused confirmation names the rule, the blocked card and where a card may go', () => {
  it('graph_anchor_closed tells the person why and lists the attachable cards (ko / en / ja)', async () => {
    const e = await refuse('graph_anchor_closed', anchorParams)
    expect(e.blocked?.attachable).toEqual(['#3'])
    const ko = words(e)
    expect(ko).toContain('다음 카드가 이미 실행된 카드 뒤에는 새 카드를 붙일 수 없어')
    expect(ko).toContain('대상 카드: A 둘째 카드.')
    expect(ko).toContain('붙일 수 있는 카드: #3.')
    expect(ko).not.toContain('SERVER_MESSAGE')
    i18n.global.locale.value = 'en'
    expect(words(e)).toContain('Cards you can attach to: #3.')
    i18n.global.locale.value = 'ja'
    expect(words(e)).toContain('付けられるカード: #3。')
  })
  it('graph_discarded_card_link names the discarded card and what to do (ko / en / ja)', async () => {
    const e = await refuse('graph_discarded_card_link', { node_keys: ['gn_a'] })
    const ko = words(e)
    expect(ko).toContain('폐기된 카드에는 선을 이을 수 없습니다.')
    expect(ko).toContain('대상 카드: A 둘째 카드.')
    expect(ko).not.toContain('SERVER_MESSAGE')
    i18n.global.locale.value = 'en'
    expect(words(e)).toContain('An arrow cannot be drawn to or from a discarded card.')
    i18n.global.locale.value = 'ja'
    expect(words(e)).toContain('破棄されたカードには線をつなげません。')
  })
  it('graph_join_card_required asks for a join card', async () => {
    const e = await refuse('graph_join_card_required', { refusals: [{ node_key: 'gn_x', lines: [1, 2] }] })
    expect(words(e)).toContain('합류 카드를 넣으세요.')
    expect(e.blocked?.attachable).toBeUndefined()
  })
})
