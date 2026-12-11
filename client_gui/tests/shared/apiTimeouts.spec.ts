import { describe, expect, it } from 'vitest'
import api from '@shared/api'
import { probeTimeout } from '@testkit/seed/shared/timeoutProbe'
import { fakeClock } from '@testkit/time/fakeClock'

// Every request starts on the 30 second default. Known slow paths get a 130 second ceiling, and a caller that sets its own
// limit keeps it. Each case sends a request that the server never answers and checks, on the fake clock, that it is given
// up exactly at the limit of its path.

const DEFAULT_LIMIT = 30_000
const LONG_LIMIT = 130_000
const ON_TIME = { giveUpBeforeLimit: false, giveUpAtLimit: true }

// The paths the file explorer builds. The group tree read always spells out whether terminal groups are included, and that
// extra parameter must not put a tree read back on the default.
const FILE_TREE_URL = '/api/v1/projects/flowgate/files/tree?branch=main'
const GROUP_TREE_URL = '/api/v1/projects/flowgate/groups/tree?branch=main'
const GROUP_BRANCH_TREE_URL = '/api/v1/projects/flowgate/git/groups/flowgate.default.0283/tree'

describe('the time limit of a request', () => {
  it('starts every request on the 30 second default', () => {
    expect(api.defaults.timeout).toBe(DEFAULT_LIMIT)
  })

  it('gives the file tree read the long ceiling', async () => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url: FILE_TREE_URL }, LONG_LIMIT)).toEqual(ON_TIME)
  })

  it('gives the group tree read the long ceiling', async () => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url: GROUP_TREE_URL }, LONG_LIMIT)).toEqual(ON_TIME)
  })

  it.each([
    ['including', `${GROUP_TREE_URL}&include_terminal=true`],
    ['without', `${GROUP_TREE_URL}&include_terminal=false`],
  ])('keeps the long ceiling on a group tree read %s terminal groups', async (_variant, url) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url }, LONG_LIMIT)).toEqual(ON_TIME)
  })

  it('keeps the tree read of a group branch on the long ceiling through the Git path rule', async () => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url: GROUP_BRANCH_TREE_URL }, LONG_LIMIT)).toEqual(ON_TIME)
  })

  it.each([
    '/api/v1/projects',
    '/api/v1/projects/flowgate/documents',
    '/api/v1/projects/flowgate/groups/flowgate.default.0283/documents',
    '/api/v1/auth/refresh',
    '/api/v1/dashboard/events',
  ])('does not widen the long ceiling to the ordinary read %s', async (url) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url }, DEFAULT_LIMIT)).toEqual(ON_TIME)
  })

  // The start of an AI call answers only after the server admitted it, which can take longer than the default. Only the
  // start gets the ceiling.
  it.each([
    ['/api/v1/ai-invoke/start', LONG_LIMIT],
    ['/api/v1/ai-invoke/active', DEFAULT_LIMIT],
    ['/api/v1/ai-invoke/aiv2_20261108_000001', DEFAULT_LIMIT],
    ['/api/v1/ai-invoke/providers', DEFAULT_LIMIT],
  ])('gives %s the limit of %i ms', async (url, limit) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url }, limit)).toEqual(ON_TIME)
  })

  // Only a request still on the default is raised: a caller that decided its own limit is not overridden.
  it('lets a limit set by the caller win over the ceiling of the path', async () => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'get', url: FILE_TREE_URL, timeout: 5_000 }, 5_000)).toEqual(ON_TIME)
  })
})
