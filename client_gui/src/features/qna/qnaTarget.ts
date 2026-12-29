import type { InspectorEventScope } from '@/features/project/useInspectorResource'

export type QnaReadOnly = 'conflict' | 'revision' | 'archived' | null

export interface QnaTargetLine {
  /** The line's place on the card (instruction, report, …); names the document on a question. */
  readonly slot?: string
  readonly docId: string | null
  readonly docType: string | null
  readonly hasBody?: boolean
  readonly bodyState?: string | null
}

/** The document whose questions are read; the Inspector's target satisfies it. */
export interface QnaTarget extends InspectorEventScope {
  readonly cardDocuments: readonly QnaTargetLine[]
  readonly readOnly: QnaReadOnly
  /** Document type of `docId`, when known. */
  readonly docType?: string | null
  /** The card's run: the documents it works on and the questions of all its attempts; absent or null without one. */
  readonly nodeRun?: QnaTargetRun | null
}

export interface QnaTargetRun {
  /** The card's attempt: a new one ends the unanswered questions of the ones before. */
  readonly attemptId?: string | null
  readonly instructionDocId?: string | null
  readonly resultDocId?: string | null
  readonly raisedQuestions?: readonly { readonly itemId: number; readonly docId: string; readonly docType: string | null }[]
}
