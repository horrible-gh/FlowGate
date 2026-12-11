import { settle } from '@testkit/time/settle'

const MAX_TURNS = 200

/**
 * Wait until `condition` holds. It holds when it returns without throwing and without a falsy value other than
 * `undefined`, so both `() => wrapper.find('x').exists()` and `() => { expect(a).toBe(1) }` work. A condition that is
 * already true returns at once. Waiting is counted in event-loop turns, never in real time.
 */
export async function waitUntil(condition: () => unknown, turns = MAX_TURNS): Promise<void> {
  let lastError: unknown
  for (let i = 0; i <= turns; i += 1) {
    try {
      const result = await condition()
      if (result === undefined || Boolean(result)) return
      lastError = new Error('waitUntil: the condition stayed false')
    } catch (error) {
      lastError = error
    }
    await settle()
  }
  throw lastError
}
