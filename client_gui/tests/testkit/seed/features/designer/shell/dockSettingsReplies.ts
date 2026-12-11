// The signed-in person's saved settings (GET and PATCH of the settings route) as the Designer shell reads and saves its Dock sizes.
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'

export const UI_SETTINGS_PATH = '/api/v1/me/ui-settings'

export interface DockSettingsServer {
  /** What the server holds; `null` makes every read fail. A save merges its fields in. */
  stored: Record<string, unknown> | null
  reads: RouteHandle
  saves: RouteHandle
  /** The body of every save so far, oldest first. */
  saved(): unknown[]
  /** The next save is refused (nothing is stored). */
  refuseNextSave(): void
  /** Reads wait from now on; `release()` answers them (and later reads) with what the server holds then. */
  holdReads(): { release: () => void }
}

/** Answer the settings route: the three Dock sizes live in the fields `designer_left_width`, `designer_right_width`, `designer_bottom_height`. */
export function dockSettingsServer(initial: Record<string, unknown> | null = {}): DockSettingsServer {
  let refuseNext = false
  const server: DockSettingsServer = {
    stored: initial,
    reads: undefined as unknown as RouteHandle,
    saves: undefined as unknown as RouteHandle,
    saved: () => server.saves.requests.map((request) => request.body),
    refuseNextSave: () => { refuseNext = true },
    holdReads: () => {
      const hold = apiFake.hold()
      apiFake.on(`GET ${UI_SETTINGS_PATH}`, hold.reply)
      return { release: () => hold.release(readReply()) }
    },
  }
  const readReply = () => server.stored === null
    ? serverError('settings read failed')
    : apiFake.ok({ ok: true, settings: { ai_finished_card_retention_minutes: -1, ...server.stored } })
  server.reads = apiFake.on(`GET ${UI_SETTINGS_PATH}`, () => readReply())
  server.saves = apiFake.on(`PATCH ${UI_SETTINGS_PATH}`, (request) => {
    if (refuseNext) {
      refuseNext = false
      return serverError('offline')
    }
    server.stored = { ...(server.stored ?? {}), ...(request.body as Record<string, unknown>) }
    return apiFake.ok({ ok: true, settings: server.stored })
  })
  return server
}
