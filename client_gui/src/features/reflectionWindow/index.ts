// public surface of the Commit reflection (commit reflection) screens: the card's summary for its documents tab line, the
// Commit reflection window and the Compare files window (both modeless, view only). Openers call `openReflectionResultWindow`;
// the document windows' host mounts `ReflectionWindows` once. The server API is read-only (F99-2).
export { default as ReflectionWindows } from './ReflectionWindows.vue'
export * from './reflectionWindows'
export * from './reflectionModel'
export { default as ReflectionChangeBadge } from './ReflectionChangeBadge.vue'
export { reflectionZipDownload, type ReflectionSummary } from './reflectionApi'
export { useReflectionSummary, type ReflectionSummaryState } from './useReflectionSummary'
