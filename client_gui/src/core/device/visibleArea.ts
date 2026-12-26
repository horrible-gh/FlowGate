import { readonly, ref } from 'vue'

/** The part of the page a person sees, in CSS px: an on-screen keyboard takes its room from it, not from the page. */
export interface VisibleArea {
  readonly top: number
  readonly height: number
}

const area = ref<VisibleArea | null>(null)
let installed = false

function read(): void {
  const viewport = window.visualViewport
  area.value = viewport ? { top: viewport.offsetTop, height: viewport.height } : null
}

/** Kept current from the first use on; null where the browser does not tell it. */
export function useVisibleArea() {
  if (!installed && typeof window !== 'undefined') {
    installed = true
    read()
    window.visualViewport?.addEventListener('resize', read)
    window.visualViewport?.addEventListener('scroll', read)
  }
  return readonly(area)
}
