// the kind switch offered from the start card's context menu. It is the Inspector badge's own
// (useKindSwitch: the same rule, the same reads and events, the same call), made for the card whose menu is open, so the
// badge and the menu are shown, locked and released alike. The Shell lends it to the Center session's card menu.
import { computed, shallowRef } from 'vue'
import type { InspectorHost } from '../../inspectorHost'
import { toInspectorTarget } from '../../inspectorTarget'
import type { KindSwitchKind } from './kindSwitchModel'
import { useKindSwitch } from './useKindSwitch'

/** A card with its Flow, as the Inspector gets the selected one. */
type CardSelection = Exclude<Parameters<typeof toInspectorTarget>[0], undefined>

export function useCardKindSwitch(host: InspectorHost) {
  const card = shallowRef<(() => CardSelection) | null>(null)
  const target = computed(() => toInspectorTarget(card.value?.() ?? null))
  const { availability, to, run } = useKindSwitch(() => target.value, host)

  return {
    /** The card whose menu is open, read live; null when it closed (nothing is read then). */
    watch: (selection: (() => CardSelection) | null) => {
      card.value = selection
    },
    /** The kind the card switches to and the message key of why it cannot now; null when it has no switch. */
    offer: (): { to: KindSwitchKind; reasonKey: string | null } | null => {
      const { visible, reason } = availability.value.switch
      return visible && to.value ? { to: to.value, reasonKey: reason === null ? null : `gui.inspector.kindSwitch.${reason}` } : null
    },
    run: () => {
      void run()
    },
  }
}
