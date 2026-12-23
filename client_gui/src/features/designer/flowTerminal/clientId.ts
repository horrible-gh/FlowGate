// One random id per browser tab, sent with POST /terminal/sessions. sessionStorage keeps it across a reload of the
// tab, so the server takes the reloaded screen for the same one.
const KEY = 'fg_terminal_client_id'
/** Used only when the browser refuses storage: the id then lasts as long as the page. */
let memory: string | null = null

// randomUUID is missing on a plain-http origin.
const newId = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`

export function terminalClientId(): string {
  try {
    let id = sessionStorage.getItem(KEY)
    if (!id) {
      id = newId()
      sessionStorage.setItem(KEY, id)
    }
    return id
  } catch {
    return (memory ??= newId())
  }
}
