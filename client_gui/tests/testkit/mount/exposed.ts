import { proxyRefs } from 'vue'

/**
 * The members a component opened itself (`defineExpose`). Reading or writing any other name fails at once, so a test
 * cannot reach into a component's inner state. Refs are unwrapped.
 */
export function exposed<T extends object = Record<string, unknown>>(wrapper: { vm: unknown }): T {
  const instance = (wrapper.vm as { $: { exposed: Record<string, unknown> | null } }).$
  const raw = instance.exposed
  if (!raw) throw new Error('exposed: the component exposes nothing (it has no defineExpose)')
  const view = proxyRefs(raw) as Record<string, unknown>
  const check = (key: string | symbol): void => {
    if (typeof key === 'string' && !(key in raw)) {
      throw new Error(`exposed: "${key}" is not exposed by the component (exposed: ${Object.keys(raw).join(', ') || 'nothing'})`)
    }
  }
  return new Proxy(view, {
    get(target, key) {
      check(key)
      return Reflect.get(target, key)
    },
    set(target, key, value) {
      check(key)
      return Reflect.set(target, key, value)
    },
  }) as T
}
