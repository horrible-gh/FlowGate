import { beforeEach, describe, expect, it } from 'vitest'
import TaskSlots from '@/features/designer/inspector/features/taskCard/TaskSlots.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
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

describe('TaskSlots', () => {
  it('draws both lines without a document on a Node without one, with no "not yet" text and no add entry', async () => {
    const { wrapper } = await mountApp(TaskSlots, { props: { target: withFacts(SEQUENCE_TR, 'T', NO_DOCUMENT) } })
    await settle()
    const rows = wrapper.findAll('[data-test="inspector-slot"]')
    expect(rows.map((row) => row.get('[data-test="inspector-slot-state"]').attributes('title'))).toEqual(['문서 없음', '실행 후'])
    expect(wrapper.text()).not.toContain('아직 없음')
    expect(wrapper.find('[data-test="inspector-slot-write"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('＋')
  })
})
