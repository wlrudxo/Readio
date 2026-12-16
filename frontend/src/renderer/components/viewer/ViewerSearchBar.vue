<script setup lang="ts">
import { t } from "../../i18n";
import { computed, nextTick, ref, watch } from "vue";
import { ChevronDown, ChevronUp, Plus, Search, X } from "lucide-vue-next";

const props = defineProps<{
  open: boolean;
  query: string;
  currentIndex: number;
  total: number;
  focusRequest: number;
}>();

const emit = defineEmits<{
  close: [];
  next: [];
  previous: [];
  "open-panel": [];
  search: [];
  "update-query": [value: string];
}>();

const inputRef = ref<HTMLInputElement | null>(null);

const positionLabel = computed(() => {
  if (props.total <= 0) return "0 / 0";
  return `${props.currentIndex + 1} / ${props.total}`;
});

watch(
  () => props.open,
  (open) => {
    if (!open) return;
    void nextTick().then(() => {
      inputRef.value?.focus();
      inputRef.value?.select();
    });
  },
);

watch(
  () => props.focusRequest,
  () => {
    if (!props.open) return;
    void nextTick().then(() => {
      inputRef.value?.focus();
      inputRef.value?.select();
    });
  },
);
</script>

<template>
  <Transition
    enter-active-class="transition-all duration-150 ease-out"
    leave-active-class="transition-all duration-100 ease-in"
    enter-from-class="-translate-y-2 opacity-0"
    leave-to-class="-translate-y-2 opacity-0"
  >
    <div
      v-if="open"
      class="pointer-events-auto absolute left-1/2 top-12 z-[90] flex w-[26rem] max-w-[calc(100%-2rem)] -translate-x-1/2 items-center gap-2 rounded-2xl border border-border/60 bg-card/95 px-3 py-2 shadow-xl shadow-black/10 backdrop-blur"
    >
      <Search :size="17" class="shrink-0 text-faint-foreground" />
      <input
        ref="inputRef"
        :value="query"
        class="min-w-0 flex-1 bg-transparent text-sm font-semibold text-foreground outline-none placeholder:text-faint-foreground"
        :placeholder="t('searchBar.searchText')"
        @input="emit('update-query', ($event.target as HTMLInputElement).value)"
        @keydown.enter.prevent="emit('search')"
        @keydown.esc.prevent="emit('close')"
      />
      <span class="min-w-12 text-right text-xs font-bold text-muted-foreground">{{ positionLabel }}</span>
      <button
        type="button"
        class="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        :title="t('searchBar.previousResult')"
        @click="emit('previous')"
      >
        <ChevronUp :size="17" />
      </button>
      <button
        type="button"
        class="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        :title="t('searchBar.nextResult')"
        @click="emit('next')"
      >
        <ChevronDown :size="17" />
      </button>
      <button
        type="button"
        class="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        :title="t('searchBar.showDetailedResults')"
        @click="emit('open-panel')"
      >
        <Plus :size="17" />
      </button>
      <button
        type="button"
        class="flex size-8 items-center justify-center rounded-lg text-faint-foreground transition-colors hover:bg-muted hover:text-foreground"
        :title="t('searchBar.closeSearch')"
        @click="emit('close')"
      >
        <X :size="17" />
      </button>
    </div>
  </Transition>
</template>
