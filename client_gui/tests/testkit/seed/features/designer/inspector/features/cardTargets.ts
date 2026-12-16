// Card line targets: a shared selection's target with other document facts, for the per-card line rules and parts.
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'

/** The target with another document type; `extra` replaces any other field. */
export function withFacts(base: InspectorTarget, docType: string | null, extra: Partial<InspectorTarget> = {}): InspectorTarget {
  return { ...base, docType, ...extra }
}

/** The fields of a Node that has no document and no run. */
export const NO_DOCUMENT = { docId: null, docReviewStatus: null, docStatus: null, nodeRun: null } as const
