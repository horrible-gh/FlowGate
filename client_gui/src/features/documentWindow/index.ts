// public surface of the document window: one in-tab modeless window per
// document, MD Viewer body, ✎ text editing in the same window. Openers call `openDocumentWindow`
// (the Inspector through its openDocument.ts); the App Shell mounts `DocumentWindows` once.
// and the [작성] window of a card line without a document (openSlotWriteWindow, with the
// lines written there) and the AI call window of a document (openDocumentAiWindow, with the runs it started).
export { default as DocumentWindows } from './DocumentWindows.vue'
// a card's reflection opens in the reflection window, which the same host mounts.
export { openReflectionResultWindow } from '@/features/reflectionWindow'
export * from './documentWindows'
export * from './documentWindowModel'
export { documentHistoryReasonKey, documentHistoryReasonText, documentHistoryVerdictKey, documentHistoryWhen } from './documentHistoryModel'
// the scenario table shares the document window's result glyph.
export { default as TestMarkBadge } from './TestMarkBadge.vue'
export { default as TestScenarioList } from './TestScenarioList.vue'
export { testVerdictMark, TEST_PENDING_MARK, testScenarioRows } from './specialDocumentModel'
export * from './slotWriteWindows'
export * from './documentAiWindows'
// the document upload / download: the coordinator (documentIo), the edit state registry it
// guards with, and the connected [업로드][다운로드] group the Inspector's document lines draw.
export { default as DocumentIoGroup } from './DocumentIoGroup.vue'
export {
  documentIoButtons,
  documentIoDownload,
  documentIoDraw,
  documentIoLeave,
  documentIoForget,
  documentIoNotices,
  documentIoUpload,
  dismissDocumentIoNotice,
} from './documentIo'
export {
  documentIoGuarded, documentIoHasUnresolved, documentIoMarkUnresolved, documentIoTsBegin, documentIoTsEnd,
  documentIoUnresolvedOwner,
} from './documentEditRegistry'

export * from './tsEditSession'

export { default as TestEvidenceFiles } from './TestEvidenceFiles.vue'
// case window v8: the evidence rows (one per kind) and the kind's modeless evidence window, over one shared listing.
export { default as TestEvidenceRows } from './TestEvidenceRows.vue'
export { default as TestEvidenceWindow } from './TestEvidenceWindow.vue'
export { useTestEvidence, testEvidenceKinds, type TestEvidence, type TestEvidenceSource } from './testEvidenceModel'
