import { beforeEach, describe, expect, it } from 'vitest'
import TestRunSettings from '@/features/designer/inspector/features/testRunSettings/TestRunSettings.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'

const GRAPH_TS = targetOf(SELECTIONS.graph)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('TestRunSettings', () => {
  it.each([
    ['no counts known', null],
    ['counts known', { modes: { automated: 49, manual: 6, external: 2 } }],
  ])('omits the former per-case execution block when %s', async (_name, view) => {
    const { wrapper } = await mountApp(TestRunSettings, { props: { target: GRAPH_TS, view } })
    expect(wrapper.find('[data-test="inspector-test-run-settings"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="test-run-modes"]').exists()).toBe(false)
  })
})
