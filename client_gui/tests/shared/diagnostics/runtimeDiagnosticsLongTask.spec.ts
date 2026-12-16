import { beforeEach, describe, expect, it } from 'vitest'
import {
  clearDiagnostics,
  dumpDiagnostics,
  recordMarkdownParse,
  recordSseEvent,
  snapshotRecoverySource,
} from '@shared/diagnostics/runtimeDiagnostics'

// A markdown parse of 50 ms or more is promoted to a `long_task` entry. The promotion must reuse the request-local cause
// already attributed to the parse's own `markdown_parse` entry and not re-read the module's ambient recovery source,
// which a second, unrelated server event arriving before the slow parse finishes may have moved on already.

type Entry = Record<string, unknown> & { type: string }

const entriesOf = (type: string): Entry[] => (dumpDiagnostics().entries as unknown as Entry[]).filter((entry) => entry.type === type)

beforeEach(() => {
  clearDiagnostics()
})

describe('recordMarkdownParse long_task promotion', () => {
  it('promotes a slow parse to a long_task with the cause of its markdown_parse entry even after a later server event moved the ambient recovery source on', () => {
    // The cause is taken when the reload starts.
    recordSseEvent('document_explorer_refresh')
    const cause = { recovery: snapshotRecoverySource(), epoch: null }

    // An unrelated server event arrives while the slow parse this cause belongs to is still in flight.
    recordSseEvent('ping')

    recordMarkdownParse(5000, 75, cause)

    const parse = entriesOf('markdown_parse')[0]!
    const longTasks = entriesOf('long_task')
    expect(parse.lastRecoverySource).toBe('sse_event:document_explorer_refresh')
    expect(longTasks).toHaveLength(1)
    expect(longTasks[0]!.source).toBe('markdown_parse')
    expect(longTasks[0]!.lastRecoverySource).toBe(parse.lastRecoverySource)
    expect(longTasks[0]!.lastRecoverySourceAgeMs).toBe(parse.lastRecoverySourceAgeMs)
    // Not the ambient value, which by now points at the later, unrelated event.
    expect(longTasks[0]!.lastRecoverySource).not.toBe('sse_event:ping')
  })

  it('promotes an unattributed slow parse to a long_task with no recovery source and not whatever the ambient value holds', () => {
    recordSseEvent('ping')

    recordMarkdownParse(5000, 60, null)

    const longTasks = entriesOf('long_task')
    expect(longTasks).toHaveLength(1)
    expect(longTasks[0]!.lastRecoverySource).toBeNull()
    expect(longTasks[0]!.lastRecoverySourceAgeMs).toBeNull()
  })
})
