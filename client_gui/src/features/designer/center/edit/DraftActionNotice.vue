<template>
  <p v-if="notice?.kind === 'error'" class="draft-action-notice" role="alert"
    data-test="designer-draft-notice" :data-code="notice.code">
    {{ notice.message ? notice.message : t(noticeKey(notice.code), { code: notice.code }) }}
  </p>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { DraftEditState } from './draftController'

// 0156 T6 / Q589: a refused confirmation stores a notice before rereading the
// graph. Keep that reason visible through the reread, until the next edit/action.
// F104-2: a new Flow's default 요구사항 card that could not be placed (`default_card_*` codes) is told
// with its own words: the card is missing and can be dragged from the Palette. Its first save failing
// (`default_card_save_failed`) is told apart: the card is on the Canvas and the save is retried.
// F116-5: a placement rule's refusal (and a refused line change) is told in the server's words, which name the cards a new
// card may follow (`graph_anchor_closed`) or ask for a join card (`graph_join_card_required`).
defineProps<{ notice: DraftEditState['notice'] }>()
const { t } = useI18n()
const noticeKey = (code: string) => code === 'default_card_save_failed'
  ? 'gui.designer.center.default_card_save_failed'
  : code.startsWith('default_card_') ? 'gui.designer.center.default_card_failed' : 'gui.designer.center.draft_action_failed'
</script>

<style scoped>
/* F116-9: a strip above the Canvas (like the revision notice), not a box laid over it: the Canvas shrinks by
   its height, so the refusal never covers a card, and a long message wraps instead of running off.
   The strip takes at most a quarter of the Canvas area (and shrinks further if the area is short); a message
   longer than that scrolls inside the strip, so it is read to its end and the Canvas keeps its height. */
.draft-action-notice {
  order: -1;
  flex: 0 1 auto;
  box-sizing: border-box;
  max-height: 25%;
  min-height: 0;
  margin: 0;
  padding: 8px 12px;
  overflow-y: auto;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-bg);
  color: var(--fg2-danger, #c43b3b);
  overflow-wrap: anywhere;
}
</style>
