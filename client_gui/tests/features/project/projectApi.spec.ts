import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { createProject, fetchActiveProjects, suggestProjectSlug } from '@/features/project/api'
import { ProjectCreateConflictError } from '@/features/project/createConflict'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

registerAppMessages(i18n)

describe('fetchActiveProjects', () => {
  it('requests the active list and normalizes snake_case fields, dropping __SYSTEM__', async () => {
    apiFake.on('GET /api/v1/projects', apiFake.ok({
      projects: [
        {
          project_id: 'demo',
          project_name: 'Demo',
          description: null,
          color: '#112233',
          is_active: 1,
          created_at: '2026-01-01T00:00:00+09:00',
          updated_at: '2026-01-02T00:00:00+09:00',
          modules: [{ name: 'flow', title: 'Flow' }],
        },
        { project_id: '__SYSTEM__', project_name: 'system', is_active: 1 },
      ],
    }))

    const projects = await fetchActiveProjects()

    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects'])
    expect(apiFake.requests[0]!.query).toEqual({ status: 'active' })
    expect(projects).toEqual([
      {
        id: 'demo',
        name: 'Demo',
        description: '',
        color: '#112233',
        isActive: true,
        createdAt: '2026-01-01T00:00:00+09:00',
        updatedAt: '2026-01-02T00:00:00+09:00',
        modules: [{ name: 'flow', title: 'Flow' }],
      },
    ])
  })

  it('accepts a bare array response body', async () => {
    apiFake.on('GET /api/v1/projects', apiFake.ok([{ project_id: 'a', project_name: 'A', is_active: 1 }]))
    const projects = await fetchActiveProjects()
    expect(projects.map((p) => p.id)).toEqual(['a'])
  })

  it.fails('product bug: a plain string detail from the server is not kept as the message', async () => {
    apiFake.on('GET /api/v1/projects', httpError(500, { detail: '서버 점검 중입니다.' }))
    await expect(fetchActiveProjects()).rejects.toThrow('서버 점검 중입니다.')
  })

  // The adapter keeps only the server's own diagnostic; the screen owns the localized
  // general text, so no English default is put in its place.
  it('leaves the message empty without a server diagnostic (no English fallback, no transport line)', async () => {
    apiFake.on('GET /api/v1/projects', httpError(500), httpError(500, ''))
    await expect(fetchActiveProjects()).rejects.toThrow(/^$/)
    // The transport's own English line ("Request failed with status code 500") is not a server diagnostic.
    const error = await fetchActiveProjects().catch((e: unknown) => e)
    expect((error as Error).message).toBe('')
  })
})

describe('createProject', () => {
  it('sends only the fields the backend actually reads', async () => {
    apiFake.on('POST /api/v1/projects', apiFake.ok({
      project_id: 'demo', project_name: 'Demo', description: '', color: '#112233', is_active: 1,
    }))

    const created = await createProject({ name: 'Demo', id: 'demo', description: '', color: '#112233' })

    await settle()
    expect(apiFake.sequence()).toEqual(['POST /api/v1/projects'])
    expect(apiFake.requests[0]!.body).toEqual({
      project_name: 'Demo',
      project_id: 'demo',
      description: '',
      color: '#112233',
    })
    expect(created.id).toBe('demo')
    expect(created.isActive).toBe(true)
  })

  it('always sends the given project_id -- never omits it', async () => {
    apiFake.on('POST /api/v1/projects', apiFake.ok({ project_id: 'auto', project_name: 'Auto', is_active: 1 }))
    await createProject({ name: 'Auto', id: 'auto' })
    await settle()
    expect(apiFake.requests[0]!.body).toEqual({
      project_name: 'Auto',
      project_id: 'auto',
      description: null,
      color: null,
    })
  })

  it('propagates create errors (e.g. duplicate name / id conflict)', async () => {
    apiFake.on('POST /api/v1/projects', httpError(500, {
      error: { code: 'project_create_failed', message: 'Failed to create project.' },
    }))
    await expect(createProject({ name: 'Demo', id: 'demo' })).rejects.toThrow('Failed to create project.')
  })

  // a name/id taken by an archived (unlisted) project comes back as a typed conflict.
  it('turns a name / id conflict into ProjectCreateConflictError with the holder', async () => {
    apiFake.on(
      'POST /api/v1/projects',
      httpError(422, {
        detail: {
          code: 'project_archived_conflict',
          field: 'project_name',
          archived: true,
          project_id: 'test',
          project_name: 'test',
          message: 'A project with the same name already exists: test (archived; restore it or choose another value)',
        },
      }),
      httpError(422, {
        detail: { code: 'project_id_conflict', field: 'project_id', archived: false, project_id: 'demo', project_name: 'Demo' },
      }),
    )
    const error = await createProject({ name: 'test', id: 'test-new' }).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ProjectCreateConflictError)
    const conflict = error as ProjectCreateConflictError
    expect(conflict.code).toBe('project_archived_conflict')
    expect(conflict.field).toBe('project_name')
    expect(conflict.projectId).toBe('test')
    expect(conflict.projectName).toBe('test')

    const idError = (await createProject({ name: 'Demo 2', id: 'demo' }).catch((e: unknown) => e)) as ProjectCreateConflictError
    expect(idError).toBeInstanceOf(ProjectCreateConflictError)
    expect(idError.code).toBe('project_id_conflict')
    expect(idError.field).toBe('project_id')
  })

  it('leaves any other failure as a plain Error', async () => {
    apiFake.on('POST /api/v1/projects', httpError(403, { detail: { code: 'project_create_forbidden' } }))
    const error = await createProject({ name: 'Demo', id: 'demo' }).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(Error)
    expect(error).not.toBeInstanceOf(ProjectCreateConflictError)
  })
})

describe('suggestProjectSlug', () => {
  it('returns the suggested slug from /api/v1/slug/romanize', async () => {
    apiFake.on('POST /api/v1/slug/romanize', apiFake.ok({ suggested: 'demo-project' }))
    await expect(suggestProjectSlug('Demo Project')).resolves.toBe('demo-project')
    await settle()
    expect(apiFake.sequence()).toEqual(['POST /api/v1/slug/romanize'])
    expect(apiFake.requests[0]!.body).toEqual({ text: 'Demo Project' })
  })

  it('returns null for blank input without calling the API', async () => {
    await expect(suggestProjectSlug('   ')).resolves.toBeNull()
    await settle()
    expect(apiFake.requests).toEqual([])
  })

  it('propagates suggestion errors', async () => {
    apiFake.on('POST /api/v1/slug/romanize', httpError(500))
    await expect(suggestProjectSlug('Demo')).rejects.toThrow('Failed to suggest a project id.')
  })
})
