import { nextTick } from 'vue'

// Captured at load so a fake clock does not stop the macrotask turn below.
const realSetTimeout = globalThis.setTimeout

const turn = () => new Promise<void>((resolve) => { realSetTimeout(resolve, 0) })

/** Wait until pending promises and the view update they cause are done (one event-loop turn, no fake time moves). */
export async function settle(turns = 1): Promise<void> {
  for (let i = 0; i < turns; i += 1) {
    await nextTick()
    await turn()
    await nextTick()
  }
}
