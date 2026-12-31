// Per-path request timeouts, moved out of shared/api.ts. shared/api.ts applies them in its request interceptor
// and re-exports GIT_APPROVAL_TIMEOUT_MS.

// this instance had no `timeout`, so axios defaulted to
// `timeout: 0` — wait forever. When a request stalled, its promise never settled, the
// `finally { loading.value = false }` never ran, and no rejection reached the existing
// error+retry UI. The screen therefore froze on "loading" rather than showing an error,
// with no self-recovery path short of a page reload. A finite default converts that
// permanent freeze into an ordinary, retryable ECONNABORTED.
export const DEFAULT_TIMEOUT_MS = 30_000

// Endpoints that are legitimately slow, so the 30s default would abort healthy work.
// Matched on the request path, which keeps the policy in one place — a per-call
// override would have to be repeated at every call site and silently forgotten at new
// ones. Ceiling is 130s: just above the server's GIT_NET_TIMEOUT_SEC = 120 (git_service),
// so the server's own timeout is what surfaces, not ours.
const LONG_TIMEOUT_MS = 130_000
const LONG_RUNNING_PATHS = [
  /\/git\//,
  /\/files\/upload/,
  /\/files\/download/,
  // An Agent program is a file of several MB.
  /\/agent-programs\//,
  /\/search\//,
  // (root cause): the base file-tree and group-tree GETs do a
  // synchronous recursive directory walk of the storage root. On remote/UNC storage
  // that walk intermittently exceeds the 30s default and axios aborts it, surfacing
  // a tree-load error. Give these reads the same 130s ceiling the other
  // legitimately-slow endpoints get. (git group-branch tree /git/.../tree already
  // matches /\/git\// above.)
  /\/files\/tree/,
  /\/groups\/tree/,
  // the AI title of a new chat waits for one model answer, which the
  // server allows up to 90s (auto_title.TIMEOUT_SEC); a CLI model often needs more than
  // the 30s default, and the title was then dropped although the server still wrote it.
  /\/conversations\/[^/]+\/auto-title/,
  // an AI start answers only after admission — worktree check, the group's
  // first source sync (git commands of up to 120s each), lease, token, scratch. The 30s default
  // gave up on healthy starts the server went on to run, and the chat said "AI를 호출하지 못했습니다"
  // for its first call. The chat resends the same press (client_request_id) when even
  // this ceiling passes, so a slower admission is still recovered rather than started twice.
  /\/ai-invoke\/start(?:$|\?)/,
  // Voice input: transcription, a voice message upload (transcribed before it answers), a live chunk, and the
  // administrator calls that start or restart the local voice module all wait for that module.
  /\/voice\/(?:transcriptions|test|streams|enabled|default|restart)(?:$|[/?])/,
  /\/message-audio(?:$|\?)/,
]

// a final approval that carries a
// `git_action` runs the whole Git finalize inside the request — fetch (≤120s),
// ff-only + merge (≤30s each), push (≤120s) — before it answers, so the 30s default
// abandoned healthy merges mid-flight. Only that request gets this ceiling; a plain
// approve on the same path keeps the default. Decided on path + body here so a new
// call site cannot forget it.
export const GIT_APPROVAL_TIMEOUT_MS = 330_000
const GIT_APPROVAL_PATH = /\/documents\/review_transitions\/approve(?:$|\?)/
// The merge-review approval (`POST …/git/merge/{id}/approve`, group and
// project routes) also publishes inside the request — every changed path validated, then
// commit, push (≤120s), the AC approval and the slot cleanup — before it answers. It matched
// `/\/git\//` and got 130s, so an approval of 577 changed paths was
// abandoned at 130s while the server went on to merge, push and approve; the screen reported
// a connection error. This route always publishes, so there is no body test.
const GIT_MERGE_APPROVE_PATH = /\/git\/merge\/[^/]+\/approve(?:$|\?)/

function carriesGitAction(data: unknown): boolean {
  if (!data || typeof data !== 'object') return false
  const action = (data as Record<string, unknown>).git_action
  return typeof action === 'string' && action.length > 0
}

/** The raised ceiling for a known-slow request, or null to keep the default. */
export function slowRequestTimeout(method: string | undefined, path: string, data: unknown): number | null {
  if ((GIT_APPROVAL_PATH.test(path) && carriesGitAction(data)) || GIT_MERGE_APPROVE_PATH.test(path)) {
    return GIT_APPROVAL_TIMEOUT_MS
  }
  if ((method?.toUpperCase() === 'POST' && /^\/api\/v1\/flows\/[^/?]+\/runs(?:$|\?)/.test(path))
    || LONG_RUNNING_PATHS.some((re) => re.test(path))) {
    return LONG_TIMEOUT_MS
  }
  return null
}
