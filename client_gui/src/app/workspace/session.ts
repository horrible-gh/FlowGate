// What a browser refresh (F5) needs to bring the workspace back: the Designer's address. The viewed tab is the address
// itself. sessionStorage lives as long as this browser tab, and the `flowgate.user.<name>.` prefix has sign-out clear it
// (core/auth/logout).
import { useCurrentUser } from '@/core/auth/currentUser'

function storageKey(): string | null {
  const name = useCurrentUser().user.value?.username
  return name ? `flowgate.user.${name}.workspace` : null
}

export function readWorkspaceSession(): string | null {
  const key = storageKey()
  if (!key) return null
  try { return sessionStorage.getItem(key) } catch { return null }
}

/** `null` forgets it (the workspace was closed). */
export function saveWorkspaceSession(designerPath: string | null): void {
  const key = storageKey()
  if (!key) return
  try {
    if (designerPath === null) sessionStorage.removeItem(key)
    else sessionStorage.setItem(key, designerPath)
  } catch { /* Without storage a refresh shows the viewed screen alone. */ }
}
