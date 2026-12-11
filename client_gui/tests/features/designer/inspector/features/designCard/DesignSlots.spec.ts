import { beforeEach, describe, expect, it } from 'vitest'
import type { Component } from 'vue'
import DesignSlots from '@/features/designer/inspector/features/designCard/DesignSlots.vue'
import ResearchSlots from '@/features/designer/inspector/features/researchCard/ResearchSlots.vue'
import TaskSlots from '@/features/designer/inspector/features/taskCard/TaskSlots.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)
const DESIGN_CONFLICT = targetOf(SELECTIONS.conflict)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('DesignSlots', () => {
  it('draws no waiting note and names the lines for the design instruction and the design document with the rejected report in red', async () => {
    const { wrapper } = await mountApp(DesignSlots, { props: { target: DESIGN_CONFLICT } })
    await settle()
    expect(wrapper.find('[data-test="inspector-tbd"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('설계 카드는 아직 비워 두었습니다.')
    const rows = wrapper.findAll('[data-test="inspector-slot"]')
    expect(rows.map((row) => row.get('[data-test="inspector-slot-name"]').text())).toEqual(['설계 지시', '설계서'])
    expect(rows[1].get('[data-test="inspector-slot-state"]').attributes('title')).toBe('반려됨')
    expect(rows[1].classes()).toContain('is-danger')
  })

  // The design card names its two documents as the work plan edit window does; research and task keep instruction and report.
  it.each([
    ['ko', ['설계 지시', '설계서'], ['지시서', '레포트']],
    ['en', ['Design instruction', 'Design document'], ['Instruction', 'Report']],
    ['ja', ['設計指示', '設計書'], ['指示書', 'レポート']],
  ] as const)('%s: DesignSlots names its lines %j while ResearchSlots and TaskSlots keep %j', async (locale, design, other) => {
    const names = async (component: Component, target: typeof SEQUENCE_TR) => {
      const { wrapper } = await mountApp(component, { props: { target }, locale })
      await settle()
      return wrapper.findAll('[data-test="inspector-slot-name"]').map((name) => name.text())
    }
    expect(await names(DesignSlots, DESIGN_CONFLICT)).toEqual([...design])
    expect(await names(DesignSlots, withFacts(DESIGN_CONFLICT, 'D', NO_DOCUMENT))).toEqual([...design])
    expect(await names(ResearchSlots, withFacts(SEQUENCE_TR, 'NR'))).toEqual([...other])
    expect(await names(TaskSlots, withFacts(SEQUENCE_TR, 'T'))).toEqual([...other])
    const { wrapper } = await mountApp(DesignSlots, { props: { target: DESIGN_CONFLICT }, locale })
    for (const word of ['설계 문서', '설계 지시서', '設計指示書']) expect(wrapper.text()).not.toContain(word)
  })
})
