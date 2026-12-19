// Types of the special document model (specialDocumentModel.ts re-exports the public ones).
import type { TestSpecDocument, TestSpecEvidence, TestSpecResultRow } from '@/features/document'

export type TestMarkTone = 'success' | 'danger' | 'warning' | 'neutral' | 'info'

export interface TestMark {
  readonly glyph: string
  readonly tone: TestMarkTone
  /** Message key under `gui.document_window.` (the tooltip). */
  readonly key: string
}

/** A test document's flag: a mark, an optional short value after the glyph, and the tooltip's params. */
export interface TestFlag {
  readonly mark: TestMark
  readonly text: string | number | null
  readonly params: Readonly<Record<string, number>>
}

export interface ReportWords {
  readonly title: string
  readonly kind: string
  readonly run: string
  readonly overall: string
  readonly gate_pass: string
  readonly gate_block: string
  readonly summary_heading: string
  readonly summary_header: string
  readonly all: string
  readonly required: string
  readonly optional: string
  readonly cases_heading: string
  readonly cases_header: string
  readonly evidence_heading: string
  readonly unmapped_heading: string
  readonly conflicts_heading: string
  readonly none: string
  readonly source: string
  readonly carried: string
  readonly footer: string
  readonly yes: string
  readonly no: string
  readonly pending: {
    readonly run: string
    readonly state_queued: string
    readonly state_running: string
    readonly state_prepare_refused: string
    readonly state_cancelled: string
    readonly state_failed: string
    readonly cases_heading: string
    readonly cases_header: string
    readonly pending: string
    readonly not_selected: string
    readonly no_result: string
    readonly kept: string
    readonly reported: string
    readonly footer: string
  }
  /** The current-source texts of the Test Basis section: valid, stale, unverifiable. */
  readonly basis: readonly string[]
}

export interface ReportShape {
  readonly words: ReportWords
  readonly title: RegExp
  readonly kind: RegExp
  readonly run: RegExp
  readonly overall: RegExp
  readonly footer: RegExp
  readonly carried: RegExp
  readonly pendingRun: RegExp
  readonly pendingStates: readonly RegExp[]
  readonly pendingFooter: RegExp
  readonly kept: RegExp
  readonly reported: RegExp
  readonly basis: readonly RegExp[]
}

/** What `/test-document` answers for a report: its run's rows (who checked a Case and when, too) and the valid result. */
export type TestReportRecord = Pick<TestSpecDocument, 'storedRows' | 'rows'>

export type ReportRow = Omit<TestSpecResultRow, 'evidence'> & { evidence: TestSpecEvidence[] }

export interface ReportSection {
  readonly heading: string
  /** The section's lines that have text (trailing spaces cut). */
  readonly lines: string[]
}
