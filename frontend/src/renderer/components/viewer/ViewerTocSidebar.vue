<script setup lang="ts">
import { t, locale } from "../../i18n";
import { ChevronsLeft, Eye, EyeOff, LoaderCircle, Trash2 } from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { hasElectron } from "../../lib/electronBridge";
import ViewerSidebarPlayer from "./ViewerSidebarPlayer.vue";

import type { ViewerChapter } from "../../types/viewer";
import type { SegmentAudioPlayerItem } from "../../types/playback";
import { scrapCategoryLabels, type ScrapCategory, type ViewerBookmark, type ViewerScrap } from "../../lib/api";
import {
  isCompactWindowOpen,
  onCompactWindowState,
  type CompactWindowStatePayload,
} from "../../lib/compactWindowBridge";

type LeftTab = "toc" | "bookmarks" | "scraps";
const tabLabels: Record<LeftTab, string> = { toc: t("tocSidebar.contents"), bookmarks: t("sidebarPlayer.bookmark"), scraps: t("tocSidebar.clips") };
const scrapFilterOptions: (ScrapCategory | null)[] = [null, "UNKNOWN", "AUDIO_ISSUE"];

const props = defineProps<{
  bookId: string;
  bookTitle?: string | null;
  bookAuthor?: string | null;
  bookCoverUrl?: string | null;
  viewerFontFamily?: string | null;
  bookmarkedSegmentNos?: Set<number>;
  loadingBookmarks?: boolean;
  open: boolean;
  loading: boolean;
  hasError: boolean;
  chapters: ViewerChapter[];
  showChapterTitles: boolean;
  bookmarks: ViewerBookmark[];
  scraps: ViewerScrap[];
  loadingScraps?: boolean;
  selectedChapterPath: string;
  chapterProgressLabels: Record<string, string>;
  playbackAudioRevision: number;
  playbackPosition: {
    segmentNo: number | null;
    chapterTitle: string;
    chapterPercentLabel: string;
    documentPercentLabel: string;
  };
  selectedTtsSegment: SegmentAudioPlayerItem | null;
  ttsSegments: SegmentAudioPlayerItem[];
}>();

const emit = defineEmits<{
  close: [];
  "toggle-chapter-titles": [];
  select: [chapter: ViewerChapter];
  "select-bookmark": [bookmark: ViewerBookmark];
  "remove-bookmark": [bookmarkId: string];
  "select-scrap": [scrap: ViewerScrap];
  "update-scrap": [scrapId: string, category: ScrapCategory, note: string];
  "remove-scrap": [scrapId: string];
  "select-tts-segment": [segmentNo: number | null];
  "update-playing-segment": [segmentNo: number | null];
  "toggle-bookmark": [segmentNo: number];
}>();

const activeTab = ref<LeftTab>("toc");
const compactWindowOpen = ref(false);
const editingNoteId = ref("");
const noteDraft = ref("");
const scrapFilter = ref<ScrapCategory | null>(null);
function editNote(scrap: ViewerScrap) {
  editingNoteId.value = scrap.id;
  noteDraft.value = scrap.note;
}
function saveNote(scrap: ViewerScrap) {
  emit("update-scrap", scrap.id, scrap.category, noteDraft.value);
  editingNoteId.value = "";
}
function exportScraps() {
  const text = visibleScraps.value
    .map(scrap => [`[${scrapCategoryLabels[scrap.category]}] ${scrap.text}`, scrap.note].filter(Boolean).join("\n"))
    .join("\n\n");
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${props.bookTitle || "scraps"}-scraps.txt`;
  link.click();
  URL.revokeObjectURL(url);
}

function bySegment<T extends ViewerBookmark>(items: T[]) {
  return [...items].sort((left, right) => {
    const leftSegmentNo = Number(left.resolved_location?.segment_no);
    const rightSegmentNo = Number(right.resolved_location?.segment_no);
    if (Number.isFinite(leftSegmentNo) && Number.isFinite(rightSegmentNo)) {
      return leftSegmentNo - rightSegmentNo;
    }
    if (Number.isFinite(leftSegmentNo)) return -1;
    if (Number.isFinite(rightSegmentNo)) return 1;
    return String(left.created_at).localeCompare(String(right.created_at));
  });
}
const sortedBookmarks = computed(() => bySegment(props.bookmarks));
const visibleScraps = computed(() => bySegment(props.scraps.filter(scrap => !scrapFilter.value || scrap.category === scrapFilter.value)));

function bookmarkSegmentLabel(bookmark: ViewerBookmark) {
  const segmentNo = bookmark.resolved_location?.segment_no;
  return Number.isFinite(segmentNo) ? t("tocSidebar.segmentNumber", segmentNo) : t("libraryProgressBar.checkPosition");
}

function formatCreatedAt(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}

function percentLabel(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) ? `${value.toFixed(1)}%` : "-";
}

/** Titles can be hidden in viewer settings (spoilers); the number column always shows. */
function chapterDisplayTitle(chapter: ViewerChapter) {
  const numberOnlyTitle = chapter.index > 0 ? t("tocSidebar.chapterNumber", chapter.index) : t("tocSidebar.cover");
  return props.showChapterTitles ? chapter.title || numberOnlyTitle : numberOnlyTitle;
}

const currentChapterIndex = computed(() => props.chapters.findIndex((chapter) => chapter.path === props.selectedChapterPath));
const tocList = ref<HTMLElement | null>(null);

/** Opens the list at the current chapter, like Readio's table of contents. */
async function scrollToCurrentChapter() {
  await nextTick();
  tocList.value?.querySelector<HTMLElement>("[data-current-chapter]")?.scrollIntoView({ block: "center" });
}
watch(() => [activeTab.value, props.open, currentChapterIndex.value] as const, ([tab, open]) => {
  if (tab === "toc" && open) void scrollToCurrentChapter();
}, { immediate: true });

let stopCompactWindowStateListener = () => {};

function updateCompactWindowState(payload: CompactWindowStatePayload) {
  compactWindowOpen.value = Boolean(payload.open);
}

onMounted(async () => {
  if (!hasElectron) return;
  compactWindowOpen.value = await isCompactWindowOpen();
  stopCompactWindowStateListener = onCompactWindowState(updateCompactWindowState);
});

onBeforeUnmount(() => {
  stopCompactWindowStateListener();
});
</script>

<template>
  <Transition
    enter-active-class="transition-all duration-200 ease-out"
    leave-active-class="transition-all duration-200 ease-in"
    enter-from-class="-translate-x-full opacity-0"
    leave-to-class="-translate-x-full opacity-0"
  >
    <aside
      v-show="open"
      class="flex w-[21rem] shrink-0 flex-col border-r border-border/60 bg-sidebar"
    >
      <div class="flex items-center gap-1 border-b border-border/50 px-3 py-2">
        <div class="grid flex-1 grid-cols-3 gap-1 rounded-lg bg-border/70 p-1">
          <button
            v-for="(label, tab) in tabLabels"
            :key="tab"
            type="button"
            class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
            :class="activeTab === tab ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:bg-card/70 hover:text-foreground'"
            @click="activeTab = tab"
          >
            {{ label }}
          </button>
        </div>
        <button
          v-if="activeTab === 'toc'"
          type="button"
          class="flex size-7 shrink-0 items-center justify-center rounded-md text-faint-foreground transition-colors hover:bg-card/70 hover:text-soft-foreground"
          :title="showChapterTitles ? t('tocSidebar.hideChapterTitlesSpoilers') : t('tocSidebar.showChapterTitles')"
          @click="emit('toggle-chapter-titles')"
        >
          <Eye v-if="showChapterTitles" :size="14" />
          <EyeOff v-else :size="14" />
        </button>
        <button
          type="button"
          class="flex size-7 shrink-0 items-center justify-center rounded-md text-faint-foreground transition-colors hover:bg-card/70 hover:text-soft-foreground"
          :title="t('tocSidebar.collapseContents')"
          @click="emit('close')"
        >
          <ChevronsLeft :size="14" />
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto py-2">
        <div v-if="activeTab === 'toc' && loading" class="flex h-32 items-center justify-center">
          <LoaderCircle class="animate-spin text-faint-foreground" :size="18" />
        </div>

        <div v-else-if="activeTab === 'toc' && chapters.length > 0" ref="tocList" class="space-y-1 px-2">
          <button
            v-for="(chapter, position) in chapters"
            :key="chapter.path"
            :data-current-chapter="position === currentChapterIndex ? '' : undefined"
            class="flex w-full items-center gap-2 rounded-lg px-3 py-2.5 text-left transition-colors"
            :class="position === currentChapterIndex ? 'bg-card shadow-sm' : 'hover:bg-card/60'"
            @click="emit('select', chapter)"
          >
            <span class="w-6 shrink-0 text-[12px] tabular-nums text-primary">{{ String(chapter.index).padStart(2, "0") }}</span>
            <span class="min-w-0 flex-1">
              <span
                class="line-clamp-2 text-[12px] leading-snug"
                :class="position === currentChapterIndex
                  ? 'font-semibold text-foreground'
                  : currentChapterIndex >= 0 && position < currentChapterIndex ? 'text-faint-foreground' : 'text-soft-foreground'"
              >
                {{ chapterDisplayTitle(chapter) }}
              </span>
            </span>
            <span class="shrink-0 text-[10px] tabular-nums text-faint-foreground" :title="t('tocSidebar.chapterStartInBook')">
              {{ chapterProgressLabels[chapter.path] ?? "..." }}
            </span>
          </button>
        </div>

        <div
          v-else-if="activeTab === 'toc' && !hasError"
          class="px-4 py-8 text-center text-[12px] text-faint-foreground"
        >
          {{ t("tocSidebar.chapterNotFound") }}
        </div>

        <div v-else-if="activeTab === 'bookmarks' && loadingBookmarks" class="flex h-32 items-center justify-center">
          <LoaderCircle class="animate-spin text-faint-foreground" :size="18" />
        </div>

        <div v-else-if="activeTab === 'bookmarks' && sortedBookmarks.length > 0" class="space-y-0.5 px-2">
          <div
            v-for="bookmark in sortedBookmarks"
            :key="bookmark.id"
            class="group flex items-start gap-1 rounded-lg px-2 py-2 transition-colors hover:bg-card/70"
          >
            <button type="button" class="min-w-0 flex-1 text-left" @click="emit('select-bookmark', bookmark)">
              <span class="line-clamp-2 text-[13px] leading-snug text-foreground">{{ bookmark.text || bookmarkSegmentLabel(bookmark) }}</span>
              <span v-if="bookmark.resolved_location?.stale" class="mt-0.5 block text-[11px] text-warning">{{ t("tocSidebar.unlinked") }}</span>
              <span class="mt-1 block truncate text-[11px] tabular-nums text-faint-foreground">
                {{ bookmark.chapter_title || t("tocSidebar.unknown") }} · {{ percentLabel(bookmark.document_percent) }} · {{ formatCreatedAt(bookmark.created_at) }}
              </span>
            </button>
            <button
              type="button"
              class="shrink-0 rounded-md p-1 text-faint-foreground opacity-0 transition-colors hover:bg-destructive-soft hover:text-destructive group-hover:opacity-100"
              :title="t('sidebarPlayer.removeBookmark')"
              @click.stop="emit('remove-bookmark', bookmark.id)"
            >
              <Trash2 :size="14" />
            </button>
          </div>
        </div>

        <div
          v-else-if="activeTab === 'bookmarks'"
          class="px-4 py-8 text-center text-[12px] text-faint-foreground"
        >
          {{ t("tocSidebar.noBookmarksAddInPlayer") }}
        </div>

        <div v-else-if="activeTab === 'scraps' && loadingScraps" class="flex h-32 items-center justify-center">
          <LoaderCircle class="animate-spin text-faint-foreground" :size="18" />
        </div>

        <div v-else-if="activeTab === 'scraps' && scraps.length > 0" class="space-y-0.5 px-2">
          <div class="flex flex-wrap items-center gap-1.5 px-1 pb-1.5">
            <button
              v-for="option in scrapFilterOptions"
              :key="option ?? 'all'"
              type="button"
              class="rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors"
              :class="scrapFilter === option ? 'border-primary bg-primary/10 text-primary' : 'border-border/70 bg-card/60 text-muted-foreground hover:text-foreground'"
              @click="scrapFilter = option"
            >
              {{ option ? scrapCategoryLabels[option] : t("tocSidebar.all") }}
            </button>
            <button type="button" class="ml-auto text-[11px] text-primary" @click="exportScraps">{{ t("tocSidebar.export") }}</button>
          </div>
          <div
            v-for="scrap in visibleScraps"
            :key="scrap.id"
            class="group rounded-lg px-2 py-2 transition-colors hover:bg-card/70"
          >
            <div class="flex items-start gap-1">
              <button type="button" class="min-w-0 flex-1 text-left" @click="emit('select-scrap', scrap)">
                <span class="line-clamp-3 text-[13px] leading-snug text-foreground">{{ scrap.text || bookmarkSegmentLabel(scrap) }}</span>
                <span v-if="scrap.resolved_location?.stale" class="mt-0.5 block text-[11px] text-warning">{{ t("tocSidebar.unlinked") }}</span>
                <span class="mt-1 block truncate text-[11px] tabular-nums text-faint-foreground">{{ scrap.chapter_title || t("tocSidebar.unknown") }} · {{ percentLabel(scrap.document_percent) }}</span>
              </button>
              <button
                type="button"
                class="shrink-0 rounded-md p-1 text-faint-foreground opacity-0 transition-colors hover:bg-destructive-soft hover:text-destructive group-hover:opacity-100"
                :title="t('segmentContextMenu.removeClip')"
                @click.stop="emit('remove-scrap', scrap.id)"
              >
                <Trash2 :size="14" />
              </button>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center gap-1">
              <button
                v-for="(label, category) in scrapCategoryLabels"
                :key="category"
                type="button"
                class="rounded-full border px-2 py-0.5 text-[11px] transition-colors"
                :class="scrap.category === category ? 'border-primary bg-primary/10 text-primary' : 'border-transparent text-faint-foreground hover:text-soft-foreground'"
                @click="emit('update-scrap', scrap.id, category, scrap.note)"
              >
                {{ label }}
              </button>
              <button v-if="editingNoteId !== scrap.id" type="button" class="ml-auto max-w-[60%] truncate text-[11px] text-faint-foreground hover:text-primary" :title="scrap.note || undefined" @click="editNote(scrap)">{{ scrap.note || t("tocSidebar.memo") }}</button>
            </div>
            <form v-if="editingNoteId === scrap.id" class="mt-2 space-y-1.5" @submit.prevent="saveNote(scrap)">
              <textarea v-model="noteDraft" :aria-label="t('tocSidebar.clipMemo')" rows="3" class="w-full rounded-md border border-border/70 bg-card p-2 text-xs outline-none focus:border-primary" />
              <div class="flex justify-end gap-3 text-xs">
                <button type="button" class="text-muted-foreground" @click="editingNoteId = ''">{{ t("libraryBookNotes.cancel") }}</button>
                <button type="submit" class="font-semibold text-primary">{{ t("libraryBookNotes.save") }}</button>
              </div>
            </form>
          </div>
        </div>

        <div
          v-else-if="activeTab === 'scraps'"
          class="px-4 py-8 text-center text-[12px] text-faint-foreground"
        >
          {{ t("tocSidebar.noClipsRightClickTextTo") }}
        </div>
      </div>

      <ViewerSidebarPlayer
        v-show="!compactWindowOpen"
        :book-id="bookId"
        :book-title="bookTitle"
        :book-author="bookAuthor"
        :book-cover-url="bookCoverUrl"
        :viewer-font-family="viewerFontFamily"
        :bookmarked-segment-nos="bookmarkedSegmentNos ?? new Set()"
        :loading-bookmarks="Boolean(loadingBookmarks)"
        :playback-audio-revision="playbackAudioRevision"
        :playback-position="playbackPosition"
        :selected-tts-segment="selectedTtsSegment"
        :tts-segments="ttsSegments"
        @select-tts-segment="emit('select-tts-segment', $event)"
        @update-playing-segment="emit('update-playing-segment', $event)"
        @toggle-bookmark="emit('toggle-bookmark', $event)"
      />
    </aside>
  </Transition>
</template>
