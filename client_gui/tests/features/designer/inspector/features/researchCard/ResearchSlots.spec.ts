import { beforeEach, describe, expect, it } from 'vitest'
import ResearchSlots from '@/features/designer/inspector/features/researchCard/ResearchSlots.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('ResearchSlots', () => {
  it('draws an unconnected instruction line and a report line waiting for review with the document icon and the edit button', async () => {
    const { wrapper } = await mountApp(ResearchSlots, { props: { target: withFacts(SEQUENCE_TR, 'NR') } })
    await settle()
    const rows = wrapper.findAll('[data-test="inspector-slot"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].get('[data-test="inspector-slot-name"]').text()).toBe('지시서')
    expect(rows[0].get('[data-test="inspector-slot-state"]').attributes('title')).toBe('연결 전')
    expect(rows[1].get('[data-test="inspector-slot-name"]').text()).toBe('레포트')
    expect(rows[1].get('[data-test="inspector-slot-state"]').attributes('title')).toBe('검수 대기')
    expect(rows[1].classes()).toContain('is-focus')
    expect(rows[1].get('[data-test="inspector-slot-open"]').attributes('data-icon')).toBe('document')
    expect(rows[1].find('[data-test="inspector-slot-edit"]').exists()).toBe(true)
    expect(rows[0].find('[data-test="inspector-slot-open"]').exists()).toBe(false)
  })

  it('names its lines in English when the language is English', async () => {
    const { wrapper } = await mountApp(ResearchSlots, { props: { target: withFacts(SEQUENCE_TR, 'NR') }, locale: 'en' })
    expect(wrapper.findAll('[data-test="inspector-slot-name"]').map((name) => name.text())).toEqual(['Instruction', 'Report'])
  })
})
