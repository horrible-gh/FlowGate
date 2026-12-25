import { beforeEach, describe, expect, it } from 'vitest'
import CheckSettings from '@/features/designer/inspector/features/checkSettings/CheckSettings.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'

const GATE = targetOf(SELECTIONS.graphGate)

beforeEach(() => {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  projectEventFrames()
})

describe('CheckSettings', () => {
  it('draws the approval switch and the Git block off, with no invented candidates, while the settings read is not answered', async () => {
    // The settings read is held on purpose: this is the state before any read.
    apiFake.on('GET /api/v1/*', apiFake.hold().reply)
    const { wrapper } = await mountApp(CheckSettings, { props: { target: GATE } })
    expect(wrapper.find('[data-test="check-settings-usage"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="check-settings-summary"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="check-settings-hold-block"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="check-settings-git"]').exists()).toBe(true)
    expect(wrapper.get('[data-test="check-settings-auto-approve-value"]').attributes('disabled')).toBeDefined()
    expect(wrapper.findAll('[data-test="check-settings-target"] option').map((option) => option.text())).toEqual([])
  })

  it('has no Git choice on a check card inside a subflow', async () => {
    apiFake.on('GET /api/v1/*', apiFake.hold().reply)
    const { wrapper } = await mountApp(CheckSettings, { props: { target: { ...GATE, insideSubflow: true as const } } })
    expect(wrapper.find('[data-test="check-settings-auto-approve-value"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="check-settings-git"]').exists()).toBe(false)
  })
})
