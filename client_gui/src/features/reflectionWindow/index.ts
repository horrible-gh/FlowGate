// public surface of the 반영결과 (commit reflection) screens: the card's summary for its documents tab line, the
// 반영결과 window and the 파일 비교 window (both modeless, view only). Openers call `openReflectionResultWindow`;
// the document windows' host mounts `ReflectionWindows` once. The server API is read-only (F99-2).
export { default as ReflectionWindows } from './ReflectionWindows.vue'
export * from './reflectionWindows'
export * from './reflectionModel'
export { default as ReflectionChangeBadge } from './ReflectionChangeBadge.vue'
export { reflectionZipDownload, type ReflectionSummary } from './reflectionApi'
export { useReflectionSummary, type ReflectionSummaryState } from './useReflectionSummary'
