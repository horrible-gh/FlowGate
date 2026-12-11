import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  GitRequestError,
  fetchGitConfig,
  fetchGitProvision,
  gitErrorOf,
  provisionGit,
  saveGitConfig,
  testGitConnection,
} from '@/features/git/api'
import type { GitConfigSave } from '@/features/git/types'

const TOKEN = 'tok-0065-api'

const input = (overrides: Partial<GitConfigSave> = {}): GitConfigSave => ({
  repoUrl: 'https://github.com/org/repo.git',
  provider: 'github',
  username: 'dev',
  secret: TOKEN,
  baseBranch: 'v0.2',
  ...overrides,
})

const RAW_CONFIG = {
  project_id: 'p',
  repo_url: 'https://github.com/org/repo.git',
  provider: 'github',
  username: 'dev',
  secret_masked: 'ghp_****abcd',
  has_secret: true,
  base_branch: 'v0.2',
  default_finalize_action: 'wait',
  enabled: false,
  translate_url: null,
  author_name: null,
  author_email: null,
  tr_scope_stage: 'observe',
}

const PROVISION = {
  configured: true,
  enabled: true,
  base_branch: 'v0.2',
  base_path_state: 'empty',
  base_checkout_exists: false,
  adopt_snapshot: null,
  last_attempt: { result: 'failed', reason: 'x', trigger: 'manual', at: 't' },
}

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

/** The requests of one method, in order, after the pending requests had their turn. */
async function requestsOf(method: string) {
  await settle()
  return apiFake.requests.filter((request) => request.method === method)
}

describe('GET git/config', () => {
  it('maps the settings and keeps no token, not even masked', async () => {
    apiFake.on('GET /api/v1/projects/:p/git/config', apiFake.ok({ ok: true, configured: true, config: RAW_CONFIG }))
    const view = await fetchGitConfig('p 1')
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/projects/p%201/git/config' })
    expect(view).toEqual({
      configured: true,
      repoUrl: 'https://github.com/org/repo.git',
      provider: 'github',
      username: 'dev',
      baseBranch: 'v0.2',
      enabled: false,
      hasSecret: true,
    })
    expect(JSON.stringify(view)).not.toContain('****')
  })

  it('no settings: configured false with defaults', async () => {
    apiFake.on('GET /api/v1/projects/:p/git/config', apiFake.ok({ ok: true, configured: false, config: null }))
    expect(await fetchGitConfig('p')).toEqual({
      configured: false,
      repoUrl: '',
      provider: 'generic',
      username: null,
      baseBranch: 'main',
      enabled: false,
      hasSecret: false,
    })
  })
})

describe('PUT git/config', () => {
  it('sends the window fields with enabled: true and nothing else', async () => {
    apiFake.on('PUT /api/v1/projects/:p/git/config', apiFake.ok({ ok: true, configured: true, config: { ...RAW_CONFIG, enabled: true } }))
    const view = await saveGitConfig('p', input())
    const [request] = await requestsOf('PUT')
    expect(apiFake.requests.filter((r) => r.method === 'PUT')).toHaveLength(1)
    expect(request.path).toBe('/api/v1/projects/p/git/config')
    const body = request.body as Record<string, unknown>
    expect(body).toEqual({
      repo_url: 'https://github.com/org/repo.git',
      provider: 'github',
      username: 'dev',
      secret: TOKEN,
      base_branch: 'v0.2',
      enabled: true,
    })
    // Fields the settings screen owns stay unsent, so the server keeps them (exclude_unset).
    for (const key of ['default_finalize_action', 'translate_url', 'author_name', 'author_email', 'tr_scope_stage']) {
      expect(Object.keys(body), key).not.toContain(key)
    }
    expect(view.enabled).toBe(true)
    expect(JSON.stringify(view)).not.toContain(TOKEN)
  })

  it('no token typed → secret null (keep the stored one), never ""; blank username → null', async () => {
    apiFake.on('PUT /api/v1/projects/:p/git/config', apiFake.ok({ ok: true, configured: true, config: RAW_CONFIG }))
    await saveGitConfig('p', input({ secret: null, username: null }))
    await saveGitConfig('p', input({ secret: '', username: '' }))
    const puts = await requestsOf('PUT')
    expect(puts).toHaveLength(2)
    for (const request of puts) {
      expect((request.body as Record<string, unknown>).secret).toBeNull()
      expect((request.body as Record<string, unknown>).username).toBeNull()
    }
  })

  it('a refused save throws the normalized code only', async () => {
    apiFake.on('PUT /api/v1/projects/:p/git/config', httpError(422, { ok: false, error: { code: 'invalid_request', message: `bad ${TOKEN}` } }))
    const error = await saveGitConfig('p', input()).catch((e) => e)
    expect(error).toBeInstanceOf(GitRequestError)
    expect(gitErrorOf(error)).toMatchObject({ code: 'invalid_request', status: 422 })
    expect(error.message).not.toContain(TOKEN)
  })
})

describe('POST git/test-connection', () => {
  it('tests the window values before saving; a blank token goes out as null', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/test-connection',
      apiFake.ok({ ok: true, result: { reachable: true, authenticated: true, remote_default_branch: 'main', base_branch_exists: true, elapsed_ms: 12 } }),
    )
    expect(await testGitConnection('p', input())).toEqual({
      reachable: true,
      authenticated: true,
      failureCode: null,
      remoteDefaultBranch: 'main',
    })
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/projects/p/git/test-connection' })
    expect((await lastRequest()).body).toEqual({
      repo_url: 'https://github.com/org/repo.git',
      username: 'dev',
      secret: TOKEN,
      base_branch: 'v0.2',
      provider: 'github',
    })
    await testGitConnection('p', input({ secret: '' }))
    expect((await lastRequest()).body).toEqual({
      repo_url: 'https://github.com/org/repo.git',
      username: 'dev',
      secret: null,
      base_branch: 'v0.2',
      provider: 'github',
    })
  })

  it('keeps the failure code, drops the server text (it can hold the URL)', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/test-connection',
      apiFake.ok({
        ok: true,
        result: {
          reachable: true,
          authenticated: false,
          remote_default_branch: null,
          failure: { code: 'auth_failed', message: "fatal: Authentication failed for 'https://***@github.com/'" },
        },
      }),
    )
    const result = await testGitConnection('p', input())
    expect(result).toEqual({ reachable: true, authenticated: false, failureCode: 'auth_failed', remoteDefaultBranch: null })
    expect(JSON.stringify(result)).not.toContain(TOKEN)
  })

  it('an HTTP 200 { ok: false } is a request failure', async () => {
    apiFake.on('POST /api/v1/projects/:p/git/test-connection', apiFake.ok({ ok: false, error: { code: 'forbidden', message: 'x' } }))
    expect(gitErrorOf(await testGitConnection('p', input()).catch((e) => e))).toMatchObject({ code: 'forbidden' })
  })
})

describe('git/provision', () => {
  it('POST: result.status failed is an HTTP 200 answer, not an error', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/provision',
      apiFake.ok({ ok: true, result: { status: 'failed', mode: 'clone', reason: 'fatal: repository not found', provision: PROVISION } }),
    )
    const result = await provisionGit('p')
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/projects/p/git/provision' })
    expect(result).toEqual({
      status: 'failed',
      mode: 'clone',
      busy: false,
      provision: { configured: true, enabled: true, baseCheckoutExists: false, lastAttemptResult: 'failed' },
    })
    // The server reason text is not kept.
    expect(JSON.stringify(result)).not.toContain('repository not found')
  })

  it('POST: reason git_busy is told apart; ok passes through', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/provision',
      apiFake.ok({ ok: true, result: { status: 'failed', mode: 'none', reason: 'git_busy', provision: PROVISION } }),
      apiFake.ok({ ok: true, result: { status: 'ok', mode: 'none', reason: null, provision: null } }),
    )
    expect((await provisionGit('p')).busy).toBe(true)
    expect(await provisionGit('p')).toEqual({ status: 'ok', mode: 'none', busy: false, provision: null })
  })

  it('POST: a refused request (409 not_enabled) throws', async () => {
    apiFake.on('POST /api/v1/projects/:p/git/provision', httpError(409, { ok: false, error: { code: 'not_enabled', message: 'x' } }))
    expect(gitErrorOf(await provisionGit('p').catch((e) => e))).toMatchObject({ code: 'not_enabled', status: 409 })
  })

  it('GET: the Base checkout state', async () => {
    apiFake.on('GET /api/v1/projects/:p/git/provision', apiFake.ok({ ok: true, provision: PROVISION }))
    expect(await fetchGitProvision('p')).toEqual({ configured: true, enabled: true, baseCheckoutExists: false, lastAttemptResult: 'failed' })
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/projects/p/git/provision' })
  })
})
