<script setup lang="ts">
import { t } from "../../i18n";
import { Folder } from "lucide-vue-next";
import { computed } from "vue";

import { coverUrl, type LibraryBookItem, type LibraryFolder } from "../../store/libraryStore";
import LibraryTextCover from "./LibraryTextCover.vue";

// A stack of covers: up to four in a 2x2 mosaic on the top sheet, the name on a scrim below.
const props = defineProps<{
  folder: LibraryFolder;
  books: LibraryBookItem[];
  titleOf: (book: LibraryBookItem) => string;
  hideVisualAssets: boolean;
  dropTarget: boolean;
}>();
const emit = defineEmits<{ open: []; menu: [event: MouseEvent] }>();

const cells = computed(() => Array.from({ length: 4 }, (_, index) => props.books[index] ?? null));
</script>

<template>
  <div class="group relative aspect-[7/10]">
    <!-- Sheets behind the top one mark this as a folder at a glance. -->
    <div class="absolute inset-0 translate-x-1.5 -translate-y-1.5 rounded-md bg-muted ring-1 ring-black/10" />
    <div class="absolute inset-0 translate-x-0.5 -translate-y-0.5 rounded-md bg-muted ring-1 ring-black/10" />
    <article
      class="relative flex size-full cursor-pointer flex-col overflow-hidden rounded-md bg-muted shadow-sm ring-1 transition duration-200 group-hover:-translate-y-0.5 group-hover:shadow-lg"
      :class="dropTarget ? 'ring-2 ring-primary' : 'ring-black/10'"
      role="button"
      tabindex="0"
      :aria-label="t('libraryFolderTile.folder', folder.name)"
      @click="emit('open')"
      @keydown.enter="emit('open')"
      @contextmenu.prevent="emit('menu', $event)"
    >
      <div v-if="books.length" class="grid size-full grid-cols-2 grid-rows-2 gap-1 p-1.5">
        <div
          v-for="(book, index) in cells"
          :key="book?.id ?? `empty-${index}`"
          class="overflow-hidden rounded-[3px]"
          :class="book ? 'bg-card shadow-xs ring-1 ring-black/5' : 'bg-foreground/5'"
        >
          <template v-if="book">
            <img
              v-if="book.metadata?.cover_image && !hideVisualAssets"
              :src="coverUrl(book)"
              :alt="titleOf(book)"
              draggable="false"
              loading="lazy"
              decoding="async"
              class="size-full object-cover"
            >
            <LibraryTextCover v-else :book="book" :title="titleOf(book)" compact />
          </template>
        </div>
      </div>
      <div v-else class="flex size-full items-center justify-center text-muted-foreground">
        <Folder :size="40" :stroke-width="1.5" />
      </div>

      <div class="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/75 via-black/35 to-transparent px-2.5 pb-2 pt-8">
        <p class="line-clamp-2 text-[13px] font-semibold leading-snug text-white [text-wrap:pretty]">{{ folder.name }}</p>
        <p class="mt-0.5 flex items-center gap-1 text-[11px] tabular-nums text-white/75">
          <Folder :size="11" />
          {{ t("libraryFolderTile.books", books.length) }}
        </p>
      </div>
    </article>
  </div>
</template>
