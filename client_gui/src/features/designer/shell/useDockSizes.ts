// Dock sizes, saved per person. `layout.leftWidth / rightWidth / bottomHeight` are the sizes the person chose. They are
// read from the server when the Designer opens, and saved when a resize handle is let go and on Window › Reset window
// layout. A window too small for them only draws them smaller (DesignerBody / DesignerCenterColumn) — nothing here
// changes, so nothing is saved.
import { onBeforeUnmount, ref, watch } from 'vue'
import { useProjectStore } from '@/features/project'
import { resetTabShown } from '@/features/settings/preferences/designerViewSettings'
import { saveRightDockReset } from '@/features/settings/preferences/rightDockSettings'
import { resetRightDockTools } from './rightDockTools'
import {
  DESIGNER_LAYOUT_DEFAULTS,
  clampBottomHeight,
  clampLeftWidth,
  clampRightWidth,
  dockSizesFromStored,
  dockSizesOf,
  fitBottomHeight,
  fitDockWidths,
  leftColumnWidth,
  leftFolded,
  rightColumnWidth,
  rightFolded,
  sameDockSizes,
  type DesignerDockSizes,
  type DesignerFitKeep,
  type DesignerLayoutState,
} from './designerLayout'

/** The tabs Window › Reset window layout turns on again (F163-5). `file` is left out: the File tool is not in 「탭 보이기」. */
const RESET_SHOWN_TABS = ['project', 'palette', 'conversation', 'git'] as const

export function useDockSizes(layout: DesignerLayoutState) {
  const projectStore = useProjectStore()
  const SIZES_WAIT_MS = 1500
  /** False only while the first read is on its way: the Body is kept unseen so the default sizes never flash. */
  const sizesReady = ref(false)
  /** The Dock dragged last keeps its width when the Body is too narrow for both (the other gives way first). */
  const fitKeep = ref<DesignerFitKeep>(null)
  /** What the server holds, as far as this screen knows; null = unknown, so the next save is always sent. */
  let savedSizes: DesignerDockSizes | null = null
  /** A size was changed here since the read started — a late answer must not undo it. */
  let sizesTouched = false
  let sizesReadSeq = 0
  let sizesWaitTimer: ReturnType<typeof setTimeout> | null = null
  let sizesSaveChain: Promise<void> = Promise.resolve()
  let shellGone = false

  function readSizes(): void {
    const seq = ++sizesReadSeq
    sizesTouched = false
    void projectStore.loadDesignerDockSizes().then((stored) => {
      if (shellGone || seq !== sizesReadSeq) return
      if (stored) {
        const sizes = dockSizesFromStored(stored)
        savedSizes = sizes
        if (!sizesTouched) Object.assign(layout, sizes)
      }
      showBody()
    }, showBody)
  }

  function showBody(): void {
    if (sizesWaitTimer !== null) clearTimeout(sizesWaitTimer)
    sizesWaitTimer = null
    sizesReady.value = true
  }

  // The saves go one after another, each sending the sizes of its moment; equal to what the server holds = no request.
  // A failed save changes nothing on screen and shows nothing: the next let-go sends the sizes again (R §2.2).
  function saveSizes(): void {
    sizesSaveChain = sizesSaveChain.then(async () => {
      const sizes = dockSizesOf(layout)
      if (savedSizes && sameDockSizes(savedSizes, sizes)) return
      const saved = await projectStore.saveDesignerDockSizes(sizes).catch(() => false)
      savedSizes = saved ? sizes : null
    })
  }

  // A drag starts from the size on screen, which a small window may be drawing smaller than the chosen one — the
  // bounds are therefore judged against what is drawn, and the dragged size becomes the chosen one.
  function shownWidths(bodyWidth: number): { left: number; right: number } {
    return fitDockWidths(leftColumnWidth(layout), rightColumnWidth(layout), !leftFolded(layout), !rightFolded(layout), bodyWidth, fitKeep.value)
  }

  function onResizeLeft(width: number, bodyWidth: number): void {
    const shown = shownWidths(bodyWidth)
    sizesTouched = true
    fitKeep.value = 'left'
    layout.leftWidth = clampLeftWidth({ ...layout, leftWidth: shown.left, rightWidth: rightFolded(layout) ? layout.rightWidth : shown.right }, width, bodyWidth)
  }

  function onResizeRight(width: number, bodyWidth: number): void {
    const shown = shownWidths(bodyWidth)
    sizesTouched = true
    fitKeep.value = 'right'
    layout.rightWidth = clampRightWidth({ ...layout, rightWidth: shown.right, leftWidth: leftFolded(layout) ? layout.leftWidth : shown.left }, width, bodyWidth)
  }

  function onResizeBottom(height: number, columnHeight: number): void {
    sizesTouched = true
    layout.bottomHeight = clampBottomHeight({ ...layout, bottomHeight: fitBottomHeight(layout.bottomHeight, columnHeight) }, height, columnHeight)
  }

  // Window › Reset window layout: the three sizes, both Docks expanded, the first tab of each — at once, with no
  // confirmation. F163-5 (F163-1 §3.6): also the right tools back to their first state (the default tab order, the tools
  // out in a window back in the Dock, the File tool in its window place and closed — rightDockTools `resetRightDockTools`)
  // and every tab closed with × or in Preferences › Show tab turned on again (left 「Project」 included). Everything changed
  // is saved too (the sizes here, the tab switches by designerViewSettings, the order / floating tools by
  // rightDockSettings). Nothing else (Canvas view, Flow tabs, other windows) is touched; what the server is known to hold
  // at its default already sends nothing. While the saved values are still being read (or the read failed) an item
  // already at its default on screen is saved anyway (`saveRightDockReset`, `resetTabShown`), so one reset is enough: a
  // late read answer cannot bring the old order, floating tools or closed tabs back, and the server ends at the defaults.
  function resetWindowLayout(): void {
    sizesTouched = true
    fitKeep.value = null
    Object.assign(layout, DESIGNER_LAYOUT_DEFAULTS)
    saveSizes()
    resetRightDockTools()
    saveRightDockReset()
    for (const tab of RESET_SHOWN_TABS) resetTabShown(tab)
  }

  readSizes()
  sizesWaitTimer = setTimeout(showBody, SIZES_WAIT_MS)
  // Another person logging in on this screen (the session owner changes) gets their own sizes.
  watch(() => projectStore.designerSessionOwner, (owner, before) => {
    if (owner && before && owner !== before) {
      savedSizes = null
      readSizes()
    }
  })
  onBeforeUnmount(() => {
    shellGone = true
    if (sizesWaitTimer !== null) clearTimeout(sizesWaitTimer)
    sizesWaitTimer = null
  })

  return { sizesReady, fitKeep, saveSizes, onResizeLeft, onResizeRight, onResizeBottom, resetWindowLayout }
}
