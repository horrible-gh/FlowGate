import { describe, expect, it } from 'vitest'
import * as documentApi from '@/features/document'
import { inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { inspectorCardState } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

describe('the human card approval is gone from the Inspector', () => {
  it('has no approval registration and no card approval request in the document api', () => {
    // The registry is the real one, so a registration that exists must be listed before one that is missing can mean anything.
    expect(inspectorRegistry.entries.map((item) => item.key)).toContain('gateCard')
    expect(inspectorRegistry.entries.some((item) => item.key === 'cardApproval')).toBe(false)
    expect(documentApi).not.toHaveProperty('runCardApprove')
  })

  it('exposes an intervention on the general card without offering approval', () => {
    const target = { ...targetOf(SELECTIONS.graph), nodeRun: { status: 'review', intervention: { kind: 'needs_intervention', reason: 'review_not_passed:hold' } } }
    expect(inspectorCardState(target as never)).toMatchObject({ key: 'needs_intervention', approvable: false, reason: 'review_not_passed:hold' })
  })
})
