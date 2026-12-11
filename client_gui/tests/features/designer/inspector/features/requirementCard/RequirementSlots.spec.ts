import { beforeEach, describe, expect, it } from 'vitest'
import RequirementSlots from '@/features/designer/inspector/features/requirementCard/RequirementSlots.vue'
import { requirementCardSlots } from '@/features/designer/inspector/features/requirementCard/requirementCardModel'
import { mountApp } from '@testkit/mount/mountApp'
import { withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

const REQ = targetOf(SELECTIONS.unassigned)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('RequirementSlots', () => {
  it('shows a root in its workflow with the plain wording and never wf_in_progress or wf_done', async () => {
    expect(requirementCardSlots(withFacts(REQ, 'R', { docReviewStatus: 'wf_in_progress', docStatus: 'open' }))[0].state).toEqual({ key: 'slot_state.in_progress', raw: 'wf_in_progress', tone: 'running' })
    expect(requirementCardSlots(withFacts(REQ, 'R', { docReviewStatus: 'wf_done', docStatus: 'open' }))[0].state).toEqual({ key: 'slot_state.closed', raw: 'wf_done', tone: 'success' })
    const { wrapper } = await mountApp(RequirementSlots, { props: { target: withFacts(REQ, 'R', { docReviewStatus: 'wf_in_progress', docStatus: 'open' }) } })
    await settle()
    expect(wrapper.get('[data-test="inspector-slot-state"]').attributes('title')).toBe('진행 중')
    expect(wrapper.html()).not.toContain('wf_in_progress')
  })

  it('names the line requirement for R with no badge while it is being written, and bug for B in every language', async () => {
    const requirement = await mountApp(RequirementSlots, { props: { target: REQ } })
    await settle()
    expect(requirement.wrapper.get('[data-test="inspector-slot-name"]').text()).toBe('요구사항')
    expect(requirement.wrapper.find('[data-test="inspector-slot-state"]').exists()).toBe(false)
    for (const [locale, name] of [['ko', '버그'], ['en', 'Bug'], ['ja', 'バグ']] as const) {
      const bug = await mountApp(RequirementSlots, { props: { target: withFacts(REQ, 'B') }, locale })
      expect(bug.wrapper.get('[data-test="inspector-slot-name"]').text()).toBe(name)
    }
  })
})
