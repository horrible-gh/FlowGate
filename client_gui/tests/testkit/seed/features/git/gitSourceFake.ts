// In-memory GitSource: every server state the Git part reacts to (conflicts, review, base changes, connection settings, a rejected push) is replayed through it.
import type { FlowAiActivity, ProjectGitPendingRow, ProjectGitStatus } from '@/features/project'
import type { GitSource } from '@/features/git'
import type {
  GitConfigSave,
  GitConfigView,
  GitConflictSession,
  GitConnectionTest,
  GitProviders,
  GitProvisionResult,
  GitProvisionView,
  GitReview,
} from '@/features/git/types'

export const GIT_PROJECT_ID = 'p'
export const GIT_GROUP_ID = 'p.m.0001'

/** One call of a source method: its name and arguments. */
export interface SourceCall {
  method: string
  args: unknown[]
}

export interface RecordedSource<T> {
  source: T
  /** Every call of a method of `source`, in order. */
  calls: SourceCall[]
  /** The next call of `method` runs `replacement` instead of the usual answer (several calls queue up one after another). */
  once: (method: keyof T & string, replacement: (...args: any[]) => unknown) => void
}

/** Wrap the methods of a source so that each call is written to `calls`; members that are not functions stay as they are. */
export function recordCalls<T extends object>(methods: T): RecordedSource<T> {
  const calls: SourceCall[] = []
  const queued = new Map<string, Array<(...args: any[]) => unknown>>()
  const source = Object.fromEntries(
    Object.entries(methods).map(([name, member]) => {
      if (typeof member !== 'function') return [name, member]
      const recorded = (...args: unknown[]) => {
        calls.push({ method: name, args })
        const replacement = queued.get(name)?.shift()
        return (replacement ?? member)(...args)
      }
      return [name, recorded]
    }),
  ) as T
  return {
    source,
    calls,
    once: (method, replacement) => {
      queued.set(method, [...(queued.get(method) ?? []), replacement])
    },
  }
}

/** A Git error the way axios hands it over (the error normalizer reads response.status and response.data). */
export function gitError(status: number, code: string): Error {
  return Object.assign(new Error(code), {
    isAxiosError: true,
    response: { status, data: { ok: false, error: { code, message: 'server text never shown' } } },
  })
}

/** An axios error with no response: the connection dropped. */
export function gitNetworkError(): Error {
  return Object.assign(new Error('Network Error'), { isAxiosError: true })
}

export function gitStatus(overrides: Partial<ProjectGitStatus> = {}): ProjectGitStatus {
  return {
    enabled: true,
    baseBranch: 'v0.2',
    slots: [{ groupId: GIT_GROUP_ID, branch: 'flowgate_v02_0008', status: 'active', writable: true }],
    pending: [],
    baseDirty: { files: [], mergeInProgress: false, aiRun: false },
    baseUntracked: { files: [], truncated: false, total: null },
    ...overrides,
  }
}

export function pendingRow(overrides: Partial<ProjectGitPendingRow> = {}): ProjectGitPendingRow {
  return {
    groupId: GIT_GROUP_ID,
    status: 'conflict',
    mergeId: 7,
    acDocId: 'p.m.0001.0009-AC',
    reviewState: null,
    finalApprovalBound: false,
    plan: null,
    ...overrides,
  }
}

/** A conflict session of `count` files, the first `resolved` of them resolved; an open file has one marker chunk. */
export function conflictSession(count = 5, resolved = 0): GitConflictSession {
  return {
    mergeId: 7,
    branch: 'flowgate_v02_0008',
    baseBranch: 'v0.2',
    targetBranch: 'main',
    trConflict: false,
    files: Array.from({ length: count }, (_, i) => ({
      path: `src/f${i}.ts`,
      conflictCount: i < resolved ? 0 : 2,
      content: i < resolved ? `merged ${i}\n` : `head ${i}\n<<<<<<< HEAD\nours ${i}\n=======\ntheirs ${i}\n>>>>>>> flow\ntail ${i}\n`,
      resolved: i < resolved,
    })),
  }
}

/** The conflicts answer of a report revert session as the server sends it today. */
export function reportConflictSession(): GitConflictSession {
  return { ...conflictSession(2), branch: null, targetBranch: null, trConflict: true }
}

export function gitReview(overrides: Partial<GitReview> = {}): GitReview {
  return {
    mergeId: 7,
    reviewState: 'resolved_pending_review',
    fingerprint: 'fp-1',
    changes: [
      { path: 'src/a.ts', status: 'M' },
      { path: 'src/b.ts', status: 'A' },
    ],
    resolverProvider: 'Claude Opus 5',
    reconciliationKind: null,
    canApprove: true,
    canReject: true,
    ...overrides,
  }
}

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

const idle: FlowAiActivity = { active: false, runId: null, status: null, actionScope: null }
export const resolvingRun: FlowAiActivity = { active: true, runId: 'run-1', status: 'running', actionScope: 'resolve_conflict' }

export interface GitFakeState {
  status: ProjectGitStatus | null
  ai: FlowAiActivity
  conflicts: GitConflictSession
  review: GitReview
  providers: GitProviders
  fileLetters: Record<string, 'A' | 'D' | 'M'>
}

/**
 * Make a GitSource over the state `init` changes. Hand `overrides` for methods to answer differently (for the worktree part,
 * `{ worktree: worktreeSource }`); a call of any method is written to `calls`, and `once` changes the answer of the next call.
 */
export function createGitSourceFake(init: Partial<GitFakeState> = {}, overrides: Partial<GitSource> = {}) {
  const db: GitFakeState = {
    status: gitStatus(),
    ai: idle,
    conflicts: conflictSession(),
    review: gitReview(),
    providers: { providerIds: ['opus', 'sonnet'], defaultProviderId: 'opus' },
    fileLetters: {},
    ...init,
  }
  const methods = {
    loadStatus: async () => (db.status ? clone(db.status) : null),
    loadAiActivity: async () => ({ ...db.ai }),
    loadBaseFileDiff: async (_pid: string, path: string) => {
      const letter = db.fileLetters[path]
      if (!letter) throw gitError(404, 'not_found')
      const side = { exists: true, binary: false, truncated: false, size: 1, content: 'x' }
      return { branch: 'v0.2', commit: 'abc', path, status: letter, old: side, new: side }
    },
    loadReviewFileDiff: async () => {
      throw new Error('unused')
    },
    fetchConflicts: async () => clone(db.conflicts),
    startConflictAi: async () => 'run-1',
    resolveConflictFile: async () => ({ status: 'conflict', remaining: [] as string[] }),
    cancelAiRun: async () => 'cancelling',
    abortMerge: async () => undefined,
    fetchReview: async () => clone(db.review),
    approveReview: async () => ({ status: 'merged', reviewState: 'completed', reconciliationKind: null, errorCount: 0 }),
    rejectReview: async () => ({ status: 'returned_to_resolver', resolverRunId: 'run-2' }),
    fetchProviders: async () => clone(db.providers),
    finalize: async () => ({ status: 'merged' }),
    push: async () => ({ status: 'pushed' }),
    baseCommit: async () => ({ committed: true, remaining: [], remainingUntracked: [] }),
    baseRevert: async (_pid: string, files: string[]) => ({
      results: files.map((path) => ({ path, result: 'reverted' })),
      remaining: [],
    }),
    baseRemove: async (_pid: string, files: string[]) => ({
      results: files.map((path) => ({ path, result: 'removed' })),
      remainingUntracked: [],
    }),
    // The Git connection screen: no settings yet, a remote that answers, a base checkout that prepares.
    fetchGitConfig: async (): Promise<GitConfigView> => ({
      configured: false,
      repoUrl: '',
      provider: 'generic',
      username: null,
      baseBranch: 'main',
      enabled: false,
      hasSecret: false,
    }),
    testGitConnection: async (): Promise<GitConnectionTest> => ({
      reachable: true,
      authenticated: true,
      failureCode: null,
      remoteDefaultBranch: 'main',
    }),
    saveGitConfig: async (_pid: string, input: GitConfigSave): Promise<GitConfigView> => ({
      configured: true,
      repoUrl: input.repoUrl,
      provider: input.provider,
      username: input.username,
      baseBranch: input.baseBranch,
      enabled: true,
      hasSecret: true,
    }),
    provisionGit: async (): Promise<GitProvisionResult> => ({ status: 'ok', mode: 'clone', busy: false, provision: null }),
    fetchGitProvision: async (): Promise<GitProvisionView | null> => ({
      configured: true,
      enabled: true,
      baseCheckoutExists: false,
      lastAttemptResult: 'failed',
    }),
    ...overrides,
  } satisfies GitSource
  return { db, ...recordCalls<GitSource>(methods) }
}

/** A sleep that never ends on its own: polling waits until the test calls `tick`. */
export function manualSleep() {
  const waiters: Array<() => void> = []
  let requested = 0
  return {
    sleep: () => {
      requested += 1
      return new Promise<void>((resolve) => waiters.push(resolve))
    },
    /** End every sleep that is waiting. */
    tick() {
      waiters.splice(0).forEach((resolve) => resolve())
    },
    /** How many sleeps are waiting. */
    get pending() {
      return waiters.length
    },
    /** How many sleeps were asked for. */
    get requested() {
      return requested
    },
  }
}
