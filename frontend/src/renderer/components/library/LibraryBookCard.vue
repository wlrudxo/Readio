<script setup lang="ts">
import { t } from "../../i18n";
import { Check, MoreVertical, Star } from "lucide-vue-next";

import { useHoverTooltip } from "../../composables/useHoverTooltip";
import { coverUrl, type LibraryBookItem } from "../../store/libraryStore";
import LibraryProgressBar from "./LibraryProgressBar.vue";
import LibraryTextCover from "./LibraryTextCover.vue";

// Cover-only card: the title lives on the cover (image or text cover) and in the hover tooltip.
defineProps<{
  book: LibraryBookItem;
  title: string;
  hideVisualAssets: boolean;
  selected: boolean;
  progressAlwaysVisible: boolean;
}>();
const emit = defineEmits<{ open: [event: MouseEvent]; menu: [event: MouseEvent] }>();
const { showTooltip, hideTooltip } = useHoverTooltip();
</script>

<template>
  <article
    class="group relative aspect-[7/10] overflow-hidden rounded-md bg-muted shadow-sm ring-1 transition duration-200 hover:-translate-y-0.5 hover:shadow-lg"
    :class="selected ? 'ring-2 ring-primary' : 'ring-black/10'"
    @contextmenu="emit('menu', $event)"
  >
    <a
      :href="`#/viewer/${book.id}`"
      draggable="false"
      class="block size-full"
      :aria-label="title"
      @click.prevent="emit('open', $event)"
      @mouseenter="showTooltip($event, title)"
      @mouseleave="hideTooltip"
      @focus="showTooltip($event, title)"
      @blur="hideTooltip"
    >
      <img
        v-if="book.metadata?.cover_image && !hideVisualAssets"
        :src="coverUrl(book)"
        :alt="title"
        draggable="false"
        loading="lazy"
        decoding="async"
        class="size-full object-cover"
      >
      <LibraryTextCover v-else :book="book" :title="title" />

      <div
        class="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/75 via-black/40 to-transparent px-2.5 pb-1.5 pt-8 transition-opacity"
        :class="progressAlwaysVisible ? '' : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100'"
      >
        <LibraryProgressBar :book="book" show-label overlay />
      </div>
    </a>

    <div
      v-if="book.favorite"
      class="pointer-events-none absolute left-2 top-2 flex size-6 items-center justify-center text-amber-400 drop-shadow-[0_1px_2px_rgba(0,0,0,0.55)]"
      :title="t('libraryBookCard.favorites')"
    >
      <Star :size="17" fill="currentColor" />
    </div>
    <div
      v-if="selected"
      class="pointer-events-none absolute left-2 top-2 flex size-6 items-center justify-center rounded-full bg-primary text-primary-foreground shadow"
    >
      <Check :size="15" />
    </div>
    <button
      type="button"
      class="absolute right-2 top-2 flex size-8 items-center justify-center rounded-full bg-card/85 text-muted-foreground opacity-0 shadow-sm backdrop-blur transition-opacity hover:text-foreground group-hover:opacity-100"
      :title="t('libraryBookCard.actions')"
      @click.stop="emit('menu', $event)"
    >
      <MoreVertical :size="17" />
    </button>
  </article>
</template>
