<script setup lang="ts">
import { t } from "../../i18n";
import { ArrowLeft, Search } from "lucide-vue-next";
import type { ViewerSearchResult } from "../../composables/useViewerSearch";

const props = defineProps<{
  query: string;
  results: ViewerSearchResult[];
  currentIndex: number;
}>();

const emit = defineEmits<{
  close: [];
  select: [index: number];
}>();
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col">
    <div class="mb-4 flex items-center justify-between">
      <div>
        <p class="text-sm font-bold tracking-[0.08em] text-primary/80">{{ t("searchBar.searchText") }}</p>
        <p class="mt-1 text-xs text-faint-foreground">
          {{ t("searchPanel.query") }}
          <span class="font-bold text-soft-foreground">{{ query || "-" }}</span>
        </p>
      </div>
      <button
        type="button"
        class="flex h-8 items-center gap-1 rounded-lg border border-border/70 bg-card px-3 text-xs font-bold text-soft-foreground shadow-sm transition-colors hover:bg-muted/60 hover:text-foreground"
        @click="emit('close')"
      >
        <ArrowLeft :size="14" />
        {{ t("searchPanel.back") }}
      </button>
    </div>

    <div class="mb-3 flex items-center justify-between rounded-xl border border-border/60 bg-card/80 px-4 py-3">
      <span class="text-xs font-bold text-muted-foreground">{{ t("searchPanel.searchResults") }}</span>
      <span class="text-sm font-black text-foreground">{{ t("searchPanel.total", results.length) }}</span>
    </div>

    <div v-if="!query.trim()" class="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-border/70 bg-card/60 p-8 text-center">
      <Search :size="30" class="mb-3 text-faint-foreground" />
      <p class="text-sm font-semibold text-muted-foreground">{{ t("searchPanel.enterASearchTerm") }}</p>
    </div>

    <div v-else-if="results.length === 0" class="flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-border/70 bg-card/60 p-8 text-center">
      <Search :size="30" class="mb-3 text-faint-foreground" />
      <p class="text-sm font-semibold text-muted-foreground">{{ t("searchPanel.noResults") }}</p>
    </div>

    <div v-else class="min-h-0 flex-1 space-y-3 overflow-y-auto pr-1">
      <button
        v-for="(result, index) in results"
        :key="result.id"
        type="button"
        class="w-full rounded-2xl border bg-card p-4 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md"
        :class="
          index === currentIndex
            ? 'border-search ring-2 ring-search/40'
            : 'border-border/70 hover:border-faint-foreground/50'
        "
        @click="emit('select', index)"
      >
        <div class="mb-3 flex items-center justify-between gap-3">
          <div class="flex min-w-0 items-center gap-2">
            <span class="flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-black text-muted-foreground">
              {{ index + 1 }}
            </span>
            <span class="truncate text-sm font-black text-foreground">{{ result.chapterTitle }}</span>
          </div>
          <span class="shrink-0 text-[11px] font-bold text-faint-foreground">{{ t("searchPanel.textLocation", result.percentLabel) }}</span>
        </div>
        <p class="line-clamp-3 text-sm leading-7 text-soft-foreground">
          {{ result.previewBefore }}<mark class="rounded bg-search/40 px-0.5 font-bold text-foreground">{{ result.previewMatch }}</mark>{{ result.previewAfter }}
        </p>
      </button>
    </div>
  </div>
</template>
