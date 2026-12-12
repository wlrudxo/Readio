<script setup lang="ts">
import { computed } from "vue";

import type { LibraryBookItem } from "../../store/libraryStore";
import { viewerFontFamilyCssMap } from "../../types/viewerSettings";

// Text-only cover used when the EPUB has no cover or visual assets are hidden.
const props = defineProps<{ book: LibraryBookItem; title: string; compact?: boolean }>();

function hashHue(value: string) {
  let hash = 0;
  for (const char of value) hash = (hash * 31 + char.codePointAt(0)!) >>> 0;
  return hash % 360;
}

// Hue follows the author so a series shares one colour.
const hue = computed(() => hashHue(props.book.metadata?.author || props.book.library?.author || props.title));

const coverTitle = computed(() => props.title.replace(/\s*[(（][^()（）]*[)）]\s*$/, ""));

const imprint = computed(() => {
  const metadata = props.book.metadata;
  const raw = metadata?.label || metadata?.series || metadata?.publisher || "";
  return raw.split(/\s*[;；]\s*/)[0].replace(/株式会社|\s+/g, " ").trim();
});

const author = computed(() => props.book.metadata?.author || props.book.library?.author || "");
const volume = computed(() => props.book.metadata?.volume || "");

const palette = computed(() => ({
  "--cover-paper": `hsl(${hue.value} 28% 95%)`,
  "--cover-spine": `hsl(${hue.value} 32% 42%)`,
  "--cover-ink": `hsl(${hue.value} 30% 18%)`,
  "--cover-muted": `hsl(${hue.value} 14% 42%)`,
  "--cover-rule": `hsl(${hue.value} 22% 80%)`,
  fontFamily: viewerFontFamilyCssMap["noto-sans-jp"],
}));
</script>

<template>
  <div v-if="compact" class="text-cover flex size-full items-center justify-center" :style="palette">
    <span class="text-cover-ink text-base font-bold">{{ coverTitle.slice(0, 1) }}</span>
  </div>
  <!-- Bottom padding leaves room for the progress overlay on library cards. -->
  <div v-else class="text-cover flex size-full flex-col pb-14 pl-6 pr-4 pt-4" :style="palette">
    <p v-if="imprint" class="text-cover-muted truncate text-[10px] tracking-[0.12em]">{{ imprint }}</p>
    <div class="mt-3 h-px w-8 shrink-0 bg-[var(--cover-rule)]" />
    <h4 class="text-cover-ink mt-3 line-clamp-5 text-[15px] font-bold leading-[1.55] [text-wrap:pretty] break-words">
      {{ coverTitle }}
    </h4>
    <div class="mt-auto flex items-end justify-between gap-2 pt-3">
      <p class="text-cover-muted min-w-0 truncate text-[11px]">{{ author }}</p>
      <p v-if="volume" class="text-cover-spine shrink-0 text-2xl font-bold leading-none">{{ volume }}</p>
    </div>
  </div>
</template>

<style scoped>
.text-cover {
  position: relative;
  background: var(--cover-paper);
}

/* Spine band on the left, like a bunko cover. */
.text-cover::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 8px;
  background: var(--cover-spine);
}

.text-cover-ink {
  color: var(--cover-ink);
}

.text-cover-muted {
  color: var(--cover-muted);
}

.text-cover-spine {
  color: var(--cover-spine);
}
</style>
