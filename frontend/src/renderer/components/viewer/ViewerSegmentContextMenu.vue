<script setup lang="ts">
import { t } from "../../i18n";
import { BookmarkMinus, BookmarkPlus, Check, ChevronRight, Copy, Headphones, PlayCircle, Sparkles, UserRound } from "lucide-vue-next";
import { scrapCategoryLabels, type ScrapCategory } from "../../lib/api";
import { nextTick, ref, type CSSProperties } from "vue";
import type {
  ViewerSegmentContextMenuPayload,
  ViewerSegmentContextSpeakerOption,
} from "../../composables/useViewerSegmentContextMenu";

defineProps<{
  menu: ViewerSegmentContextMenuPayload;
  canPlay: boolean;
  canProduce: boolean;
  playButtonTitle: string;
  /** Category of this sentence's scrap, or null when it is not scrapped. */
  scrapCategory: ScrapCategory | null;
  generatingSegment: boolean;
  loadingSpeakers: boolean;
  savingSpeaker: boolean;
  speakerKey: string;
  speakerOptions: ViewerSegmentContextSpeakerOption[];
}>();

const emit = defineEmits<{
  play: [];
  scrap: [category: ScrapCategory];
  unscrap: [];
  copy: [];
  regenerate: [useRandomSeed: boolean];
  "apply-speaker": [speakerKey: string];
}>();

const rootElement = ref<HTMLElement | null>(null);
const speakerTriggerElement = ref<HTMLElement | null>(null);
const speakerSubmenuElement = ref<HTMLElement | null>(null);
const speakerSubmenuOpen = ref(false);
const speakerSubmenuStyle = ref<CSSProperties>({});
const submenuViewportMargin = 12;

async function openSpeakerSubmenu() {
  speakerSubmenuOpen.value = true;
  await nextTick();
  const trigger = speakerTriggerElement.value;
  const submenu = speakerSubmenuElement.value;
  if (!trigger || !submenu) return;

  const triggerRect = trigger.getBoundingClientRect();
  const submenuRect = submenu.getBoundingClientRect();
  const availableHeight = Math.max(120, window.innerHeight - submenuViewportMargin * 2);
  const preferredLeft = triggerRect.right;
  const fallbackLeft = triggerRect.left - submenuRect.width;
  const maxLeft = window.innerWidth - submenuRect.width - submenuViewportMargin;
  const opensRight = preferredLeft + submenuRect.width <= window.innerWidth - submenuViewportMargin;
  const rawLeft = opensRight ? preferredLeft : fallbackLeft;
  const rawTop = triggerRect.top;

  speakerSubmenuStyle.value = {
    left: `${Math.min(Math.max(submenuViewportMargin, rawLeft), Math.max(submenuViewportMargin, maxLeft))}px`,
    top: `${Math.min(
      Math.max(submenuViewportMargin, rawTop),
      Math.max(submenuViewportMargin, window.innerHeight - submenuRect.height - submenuViewportMargin),
    )}px`,
    maxHeight: `${availableHeight}px`,
  };
}

function closeSpeakerSubmenu() {
  speakerSubmenuOpen.value = false;
}

defineExpose({
  rootElement,
});
</script>

<template>
  <div
    ref="rootElement"
    class="fixed z-[210] min-w-56 overflow-visible rounded-xl border border-border bg-card p-1.5 text-sm shadow-xl"
    :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
    @click.stop
    @contextmenu.prevent
  >
    <button
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
      :disabled="!canPlay"
      :title="playButtonTitle"
      @click="emit('play')"
    >
      <Headphones :size="15" class="text-primary/80" />
      <span>{{ t("segmentContextMenu.playAudio") }}</span>
    </button>
    <button
      v-for="(label, category) in scrapCategoryLabels"
      :key="category"
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      :class="scrapCategory === category ? 'bg-primary/10 text-primary' : ''"
      @click="emit('scrap', category)"
    >
      <BookmarkPlus :size="15" class="text-primary/80" />
      <span class="min-w-0 flex-1">{{ t("segmentContextMenu.clip", label) }}</span>
      <Check v-if="scrapCategory === category" :size="14" class="shrink-0" />
    </button>
    <button
      v-if="scrapCategory"
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      @click="emit('unscrap')"
    >
      <BookmarkMinus :size="15" class="text-primary/80" />
      <span>{{ t("segmentContextMenu.removeClip") }}</span>
    </button>
    <button
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground"
      @click="emit('copy')"
    >
      <Copy :size="15" class="text-primary/80" />
      <span>{{ t("segmentContextMenu.copyText") }}</span>
    </button>
    <button
      v-if="canProduce"
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
      :disabled="generatingSegment"
      @click="emit('regenerate', false)"
    >
      <PlayCircle :size="15" class="text-primary/80" />
      <span>{{ t("segmentContextMenu.regenerateAudio") }}</span>
    </button>
    <button
      v-if="canProduce"
      type="button"
      class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
      :disabled="generatingSegment"
      @click="emit('regenerate', true)"
    >
      <Sparkles :size="15" class="text-primary/80" />
      <span>{{ t("segmentContextMenu.regenerateWithRandomSeed") }}</span>
    </button>
    <div
      v-if="canProduce"
      class="relative"
      @mouseenter="openSpeakerSubmenu"
      @mouseleave="closeSpeakerSubmenu"
    >
      <button
        ref="speakerTriggerElement"
        type="button"
        class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="loadingSpeakers || savingSpeaker"
        @focus="openSpeakerSubmenu"
      >
        <UserRound :size="15" class="text-primary/80" />
        <span class="min-w-0 flex-1">{{ t("segmentsSection.speaker") }}</span>
        <ChevronRight :size="14" class="text-faint-foreground" />
      </button>
      <div
        ref="speakerSubmenuElement"
        class="fixed z-[211] min-w-40 overflow-y-auto rounded-xl border border-border bg-card p-1.5 text-sm shadow-xl"
        :style="speakerSubmenuStyle"
        :class="speakerSubmenuOpen ? 'block' : 'hidden'"
      >
        <div
          v-if="loadingSpeakers"
          class="px-3 py-2 text-faint-foreground"
        >
          {{ t("segmentContextMenu.loading") }}
        </div>
        <div
          v-else-if="speakerOptions.length === 0"
          class="px-3 py-2 text-faint-foreground"
        >
          {{ t("segmentContextMenu.noSpeaker") }}
        </div>
        <template v-else>
          <button
            v-for="speaker in speakerOptions"
            :key="speaker.speakerKey"
            type="button"
            class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-soft-foreground transition-colors hover:bg-muted/60 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
            :class="speakerKey === speaker.speakerKey ? 'bg-primary/10 text-primary' : ''"
            :disabled="savingSpeaker"
            @click="emit('apply-speaker', speaker.speakerKey)"
          >
            <span class="min-w-0 flex-1 truncate">{{ speaker.name }}</span>
            <Check
              v-if="speakerKey === speaker.speakerKey"
              :size="14"
              class="shrink-0"
            />
          </button>
        </template>
      </div>
    </div>
  </div>
</template>
