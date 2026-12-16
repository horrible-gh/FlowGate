// Makes the Error a refused request throws carry the response body's own message, as a caller's wrapper may do.
import { onTestFinished } from 'vitest'
import api from '@shared/api'

/**
 * From now on a refusal whose body is `{ error: { message } }` reaches the feature api with `Error.message` equal to
 * that body message instead of the transport line. A body without a message keeps the transport line.
 * The interceptor is removed when the test ends.
 */
export function repeatBodyMessageInError(): void {
  const id = api.interceptors.response.use(undefined, (error: { message: string; response?: { data?: unknown } }) => {
    const message = (error.response?.data as { error?: { message?: unknown } } | undefined)?.error?.message
    if (typeof message === 'string' && message) error.message = message
    return Promise.reject(error)
  })
  onTestFinished(() => api.interceptors.response.eject(id))
}
