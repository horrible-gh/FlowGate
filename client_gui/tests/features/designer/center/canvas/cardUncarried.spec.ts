import { describe, expect, it } from 'vitest'
import en from '@/app/i18n/en'
import ja from '@/app/i18n/ja'
import ko from '@/app/i18n/ko'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import { toVueFlowNodes, type FlowGateNodeData } from '@/features/designer/center/canvas/vueFlowMapping'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'

describe('the Canvas card carries the not-handed-over chip', () => {
  const graph = (uncarried: unknown) => ({
    flowId: 'f', nodes: [{ id: 'gn_a', kind: 'plan', title: '카드', state: null, x: 0, y: 0,
      nodeRun: { status: 'open', openedAt: null, finishedAt: null, resultDocId: null, uncarriedChanges: uncarried } }],
    edges: [],
  }) as unknown as FlowGraph

  it('takes the chip from the node run and shows none without it', () => {
    expect(toVueFlowNodes(graph({ attempts: 1, files: 2, unknown: false }), null)[0].data.uncarried)
      .toEqual({ files: 2, attempts: 1, unknown: false })
    expect(toVueFlowNodes(graph(null), null)[0].data.uncarried).toBeUndefined()
  })
})

describe('FlowNodeCard shows the not-handed-over chip', () => {
  const card = async (uncarried?: FlowGateNodeData['uncarried'], locale: 'ko' | 'en' | 'ja' = 'ko') => {
    const data: FlowGateNodeData = { kind: 'plan', title: '카드', state: null, selected: false, ...(uncarried ? { uncarried } : {}) }
    const { wrapper } = await mountApp(FlowNodeCard, { props: { id: 'gn_a', data }, stubs: commonStubs, locale })
    return wrapper.find('[data-test="designer-canvas-node-uncarried"]')
  }

  it('shows the count and the hover sentence in Korean', async () => {
    const chip = await card({ attempts: 1, files: 2, unknown: false })
    expect(chip.text()).toBe('미인계 2')
    expect(chip.attributes('title')).toBe(
      '미인계 2 · 이전 시도 1개의 커밋 안 된 변경 2개 파일을 이번 시도는 이어받지 않았습니다. 변경은 지워지지 않고 이전 작업 폴더(또는 중지 시 보존본)에 남아 있습니다.')
  })

  it('says so when a count could not be read', async () => {
    const chip = await card({ attempts: 1, files: 0, unknown: true })
    expect(chip.text()).toBe('미인계 ?')
    expect(chip.attributes('title')).toContain('일부 시도는 변경 수를 읽지 못했습니다.')
  })

  it('shows no chip without the not-handed-over fact', async () => {
    expect((await card()).exists()).toBe(false)
  })

  it('has every string in Korean, English and Japanese', async () => {
    for (const messages of [ko, en, ja]) {
      const strings = messages.designer.center.uncarried
      for (const key of ['flag', 'flag_unknown', 'title', 'unknown'] as const) expect(typeof strings[key]).toBe('string')
    }
    expect((await card({ attempts: 2, files: 3, unknown: false }, 'en')).text()).toBe('Not carried 3')
  })
})
