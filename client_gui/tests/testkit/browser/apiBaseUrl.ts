import { vi } from 'vitest'

// Sets the API base URL the client reads (VITE_API_BASE_URL) for this test only: the vitest config puts the real value
// back afterwards (unstubEnvs). `apiFake` reads the same value, so it still strips the base path from recorded requests.
export function apiBaseUrl(value: string): void {
  vi.stubEnv('VITE_API_BASE_URL', value)
}
