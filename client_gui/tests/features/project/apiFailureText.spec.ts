import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { listAiGroups } from '@/features/ai/api'
import { createProject } from '@/features/project/api'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { repeatBodyMessageInError } from '@testkit/seed/shared/errorMessageRepeats'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'

registerAppMessages(i18n)

describe('failures of the Project and AI requests', () => {
  it('Project and AI keep a body message of the refusal, also when the Error repeats it, and a transport line with an empty body stays empty', async () => {
    const clock = fakeClock()
    const message = 'The group is archived; restore it before creating a chat.'
    const archived = httpError(409, { ok: false, error: { code: 'group_archived', message } })
    apiFake.on('POST /api/v1/projects', archived, archived, httpError(502, {}))
    apiFake.on('GET /api/v1/ai-groups', archived)
    const input = { name: '프로젝트 가', id: 'demo' }

    // The thrown Error carries the transport's own line, so the body message is the only server wording.
    const plainCreate = await createProject(input).catch((error: unknown) => error)
    expect((plainCreate as Error).message).toBe(message)
    const plainList = await listAiGroups().catch((error: unknown) => error)
    expect((plainList as Error).message).toBe(`${message} (group_archived)`)

    // The thrown Error repeats the body message (Error.message == response message, message != code).
    repeatBodyMessageInError()
    const repeatedCreate = await createProject(input).catch((error: unknown) => error)
    expect((repeatedCreate as Error).message).toBe(message)
    const repeatedList = await listAiGroups().catch((error: unknown) => error)
    expect((repeatedList as Error).message).toBe(`${message} (group_archived)`)

    // With an empty body the Error keeps the transport line, which is not the server's diagnostic.
    const badGateway = await createProject(input).catch((error: unknown) => error)
    expect((badGateway as Error).message).toBe('')

    expect(apiFake.sequence()).toEqual([
      'POST /api/v1/projects', 'GET /api/v1/ai-groups',
      'POST /api/v1/projects', 'GET /api/v1/ai-groups',
      'POST /api/v1/projects',
    ])
    expect(apiFake.requests[0]!.body).toEqual({ project_name: '프로젝트 가', project_id: 'demo', description: null, color: null })
    // The 502 started the connection recovery; let it finish so the next test starts connected.
    await restoreConnection(clock)
  })
})
