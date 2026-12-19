import { describe, expect, it } from 'vitest'
import aiRegistration from '@/features/designer/inspector/features/ai/register'
import { registrationApplies } from '@/features/designer/inspector/inspectorRegistry'
import { inspectorTabsWith, inspectorTabStripMinWidth, resolveInspectorTab } from '@/features/designer/inspector/inspectorTabs'
import { hasAiTab } from '@/features/designer/inspector/inspectorTarget'
import { target } from '@testkit/seed/features/ai/roleReplies'

describe('AI tab registration', () => {
  it.each([
    ['T', 'document', true],
    ['N', 'document', true],
    ['TS', 'document', true],
    ['WP', 'document', false],
    ['R', 'document', false],
    ['B', 'document', false],
    ['AC', 'document', false],
    ['T', 'gate', false],
    ['T', 'unknown', false],
    ['T', 'custom', true],
  ] as const)('a %s card of node type %s shows the AI tab: %s', (docType, nodeType, shown) => {
    expect(hasAiTab(target(docType, nodeType))).toBe(shown)
    expect(registrationApplies(aiRegistration, target(docType, nodeType))).toBe(shown)
    // A card of a v0.1 Flow has no node type, so it never has the tab.
    expect(hasAiTab({ ...target(docType, nodeType), nodeType: null })).toBe(false)
    expect(registrationApplies(aiRegistration, { ...target(docType, nodeType), nodeType: null })).toBe(false)
  })

  it('places the tab after settings and before Q&A, keeps room for four tabs, and falls back to documents when it disappears', () => {
    expect(inspectorTabsWith(['ai', 'settings', 'qna', 'documents'])).toEqual(['documents', 'settings', 'ai', 'qna'])
    expect(aiRegistration.order).toBeGreaterThan(500)
    expect(aiRegistration.order).toBeLessThan(700)
    expect(inspectorTabStripMinWidth(4)).toBe(237)
    expect(resolveInspectorTab('ai', ['documents', 'qna', 'settings'])).toBe('documents')
  })
})
