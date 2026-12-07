import type { InspectorEventScope } from '@/features/project/useInspectorResource'

export type QnaReadOnly = 'conflict' | 'revision' | 'archived' | null

export interface QnaTargetLine {
  readonly docId: string | null
  readonly docType: string | null
  readonly hasBody?: boolean
  readonly bodyState?: string | null
}

/** The document whose questions are read; the Inspector's target satisfies it. */
export interface QnaTarget extends InspectorEventScope {
  readonly cardDocuments: readonly QnaTargetLine[]
  readonly readOnly: QnaReadOnly
}
