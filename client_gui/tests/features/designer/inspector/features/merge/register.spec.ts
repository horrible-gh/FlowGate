import { describe, expect, it } from 'vitest'
import MergeRow from '@/features/designer/inspector/features/merge/MergeRow.vue'
import { inspectorRegistry, registrationViolations } from '@/features/designer/inspector/inspectorRegistry'
import { INSPECTOR_CONDITIONAL_TABS, INSPECTOR_TABS } from '@/features/designer/inspector/inspectorTabs'

describe('merge registration', () => {
  it('keeps the four fixed tabs, with no conditional one', () => {
    expect(INSPECTOR_TABS).toEqual(['documents', 'settings', 'ai', 'qna'])
    expect(INSPECTOR_CONDITIONAL_TABS).toEqual([])
  })

  it('reports a tab visible or tone that is no function as a contract violation', () => {
    const modules = {
      './features/a/register.ts': {
        default: { key: 'a', order: 1, requiresDocument: false, messages: { ko: {}, en: {}, ja: {} }, tab: { key: 'documents', component: {}, visible: true, tone: 'red' } },
      },
    }
    expect(registrationViolations(modules)).toEqual(['features/a: tab visible is not a function', 'features/a: tab tone is not a function'])
  })

  it('holds the merge registration in the real registry as a row of the documents tab', () => {
    const entry = inspectorRegistry.entries.find((item) => item.key === 'merge')!
    expect(entry.tab?.key).toBe('documents')
    expect(entry.order).toBe(440)
    expect(entry.tab?.component).toBe(MergeRow)
    expect(entry.tab?.tone).toBeUndefined()
    expect(entry.requiresDocument).toBe(false)
  })
})
