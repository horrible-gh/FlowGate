import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import CardMemoButton from '@/features/designer/inspector/features/cardMemo/CardMemoButton.vue'
import GateMemoPanel from '@/features/designer/inspector/features/cardMemo/GateMemoPanel.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake } from '@testkit/network/apiFake'
import { gateServer, mountGate } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { settle } from '@testkit/time/settle'

const MEMOS_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/memos'
const MEMO_CHANGE_ROUTE = 'PATCH /api/v1/flows/:flow/nodes/:node/memos/:memo'
const BUTTON = '[data-test="designer-inspector-memo"]'
const TEXT = '[data-test="gate-memo-text"]'

const HeaderMemo = defineComponent({
  props: { target: { type: Object, required: true } },
  setup: (props) => () => h('div', [
    h(CardMemoButton, { target: props.target as InspectorTarget }),
    h(GateMemoPanel, { target: props.target as InspectorTarget }),
  ]),
})

describe('the memo of the gate header', () => {
  it('opens, closes and saves the existing memo without changing its metadata', async () => {
    const server = gateServer()
    let memo: Record<string, unknown> = { memo_id: 'm1', title: 'existing', body: 'saved memo', ai_ref: true }
    const answer = { flow_id: server.target.flowId, node_key: server.target.nodeId }
    apiFake.on(MEMOS_ROUTE, () => apiFake.ok({ ...answer, memos: [memo] }))
    apiFake.on(MEMO_CHANGE_ROUTE, (request) => {
      memo = { ...memo, ...(request.body as Record<string, unknown>) }
      return apiFake.ok({ ...answer, memo })
    })
    const wrapper = await mountGate(server, HeaderMemo)
    const textarea = () => wrapper.get(TEXT).element as HTMLTextAreaElement

    await wrapper.get(BUTTON).trigger('click')
    await settle(2)
    expect(textarea().value).toBe('saved memo')
    await wrapper.get(TEXT).setValue('discard')
    await wrapper.get('[data-test="gate-memo-close"]').trigger('click')
    expect(wrapper.find('[data-test="gate-memo-panel"]').exists()).toBe(false)
    await wrapper.get(BUTTON).trigger('click')
    await settle(2)
    expect(textarea().value).toBe('saved memo')

    await wrapper.get(TEXT).setValue('new memo')
    await wrapper.get('[data-test="gate-memo-save"]').trigger('click')
    await settle(2)
    const changes = apiFake.requests.filter((request) => request.method === 'PATCH' && /\/memos\//.test(request.path))
    expect(changes.map((request) => request.path)).toEqual([`/api/v1/flows/${server.target.flowId}/nodes/${server.target.nodeId}/memos/m1`])
    expect(changes[0]!.body).toEqual({ body: 'new memo' })
    expect(memo).toMatchObject({ title: 'existing', ai_ref: true, body: 'new memo' })
    expect(wrapper.find('[data-test="gate-memo-panel"]').exists()).toBe(false)
    expect(server.requests.decisions()).toEqual([])
  })
})
