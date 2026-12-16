<script setup lang="ts">
import { t } from "../../i18n";
import { computed, ref, watch } from "vue";
import { ChevronsRight } from "lucide-vue-next";
import type { TtsJobManifestSummary, TtsSegmentViewItem } from "./ViewerWorkspaceProduction.types";
import ViewerSearchPanel from "./ViewerSearchPanel.vue";
import ViewerWorkspaceTabProject from "./ViewerWorkspaceTabProject.vue";
import ViewerWorkspaceTabProduction from "./ViewerWorkspaceTabProduction.vue";
import ViewerWorkspaceTabSettings from "./ViewerWorkspaceTabSettings.vue";
import type { ViewerSearchResult } from "../../composables/useViewerSearch";
import type { ViewerBook } from "../../types/viewer";
import type { ChapterSegmentRange, GeneratedAudioSummary } from "../../lib/api";
import { type ViewerSettings } from "../../types/viewerSettings";

type WorkspaceTab = "project" | "production" | "viewer";

const props = defineProps<{
  bookId: string;
  book?: ViewerBook | null;
  documentError?: string;
  open: boolean;
  settings: ViewerSettings;
  settingsErrors?: string[];
  loadingTtsSegment: boolean;
  selectedTtsSegment: TtsSegmentViewItem | null;
  ttsSegments: TtsSegmentViewItem[];
  chapterRanges: ChapterSegmentRange[];
  audioSummary: GeneratedAudioSummary | null;
  loadingStatusIndex: boolean;
  statusIndexError: string;
  hasTtsSegments: boolean;
  ttsStatusEnabled: boolean;
  generatingBatchTts?: boolean;
  loadingTtsJobManifest?: boolean;
  ttsJobManifest?: TtsJobManifestSummary | null;
  documentV2Busy?: boolean;
  searchMode?: boolean;
  searchQuery?: string;
  searchResults?: ViewerSearchResult[];
  currentSearchIndex?: number;
}>();

const emit = defineEmits<{
  close: [];
  "update-settings": [patch: Partial<ViewerSettings>];
  "reset-settings": [];
  "select-tts-segment": [segmentNo: number | null];
  "generate-tts-range": [payload: {
    startSegmentNo: number | null;
    endSegmentNo: number | null;
    chapterUid?: string | null;
    includeUnprocessed: boolean;
    includeNeedsRegen: boolean;
    includeVoiceChanged: boolean;
    includeTtsChanged: boolean;
    includeCharacterChanged: boolean;
    includeGenerationSettingsChanged: boolean;
    numSteps?: number;
  }];
  "bootstrap-document-v2": [];
  "metadata-regenerated": [];
  "character-cast-saved": [];
  "tts-rules-saved": [];
  "reload-status-index": [];
  "close-search-panel": [];
  "select-search-result": [index: number];
}>();

const activeTab = ref<WorkspaceTab>("production");
const canProduce = computed(() => props.book?.can_produce === true);
watch(canProduce, (enabled) => { activeTab.value = enabled ? "production" : "viewer"; }, { immediate: true });
watch(() => props.documentError, (error) => {
  if (error && canProduce.value) activeTab.value = "project";
}, { immediate: true });

function selectTab(tab: WorkspaceTab) {
  activeTab.value = tab;
}
</script>

<template>
  <Transition
    enter-active-class="transition-all duration-200 ease-out"
    leave-active-class="transition-all duration-200 ease-in"
    enter-from-class="translate-x-full opacity-0"
    leave-to-class="translate-x-full opacity-0"
  >
    <aside
      v-show="open"
      class="flex w-[27rem] shrink-0 flex-col border-l border-border/60 bg-sidebar"
    >
      <div class="flex items-center gap-2 border-b border-border/50 px-3 py-2">
        <p v-if="props.searchMode" class="flex-1 px-1 text-sm font-semibold text-soft-foreground">{{ t("searchBar.searchText") }}</p>
        <div v-else class="grid flex-1 gap-1 rounded-lg bg-border/70 p-1" :class="canProduce ? 'grid-cols-3' : 'grid-cols-1'">
          <button
            v-if="canProduce"
            type="button"
            class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
            :class="activeTab === 'production' ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:bg-card/70 hover:text-foreground'"
            @click="selectTab('production')"
          >
            {{ t("workspaceSidebar.production") }}
          </button>
          <button
            v-if="canProduce"
            type="button"
            class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
            :class="activeTab === 'project' ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:bg-card/70 hover:text-foreground'"
            @click="selectTab('project')"
          >
            {{ t("ttsRulesSection.project") }}
          </button>
          <button
            type="button"
            class="rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
            :class="activeTab === 'viewer' ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:bg-card/70 hover:text-foreground'"
            @click="selectTab('viewer')"
          >
            {{ t("workspaceSidebar.reader") }}
          </button>
        </div>
        <button
          type="button"
          class="flex size-7 shrink-0 items-center justify-center rounded-md text-faint-foreground transition-colors hover:bg-card/70 hover:text-soft-foreground"
          :title="t('workspaceSidebar.collapseReaderPanel')"
          @click="emit('close')"
        >
          <ChevronsRight :size="14" />
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto p-3">
        <ViewerSearchPanel
          v-if="props.searchMode"
          :query="props.searchQuery ?? ''"
          :results="props.searchResults ?? []"
          :current-index="props.currentSearchIndex ?? 0"
          @close="emit('close-search-panel')"
          @select="emit('select-search-result', $event)"
        />

        <ViewerWorkspaceTabProject
          v-else-if="canProduce && activeTab === 'project'"
          :book-id="props.bookId"
          :book="props.book"
          :document-v2-busy="props.documentV2Busy"
          :audio-summary="props.audioSummary"
          :loading-audio-summary="props.loadingStatusIndex && !props.audioSummary"
          :audio-summary-error="props.statusIndexError"
          @bootstrap-document-v2="emit('bootstrap-document-v2')"
          @metadata-regenerated="emit('metadata-regenerated')"
        />

        <ViewerWorkspaceTabProduction
          v-else-if="canProduce && activeTab === 'production'"
          :book-id="props.bookId"
          :loading-tts-segment="props.loadingTtsSegment"
          :selected-tts-segment="props.selectedTtsSegment"
          :has-tts-segments="props.hasTtsSegments"
          :tts-status-enabled="props.ttsStatusEnabled"
          :generating-batch-tts="props.generatingBatchTts"
          :loading-tts-job-manifest="props.loadingTtsJobManifest"
          :tts-job-manifest="props.ttsJobManifest"
          :chapter-ranges="props.chapterRanges"
          :loading-chapter-ranges="props.loadingStatusIndex && !props.chapterRanges.length"
          :chapter-ranges-error="props.statusIndexError"
          @reload-status-index="emit('reload-status-index')"
          @generate-tts-range="emit('generate-tts-range', $event)"
          @character-cast-saved="emit('character-cast-saved')"
          @tts-rules-saved="emit('tts-rules-saved')"
        />

        <ViewerWorkspaceTabSettings
          v-else
          :can-produce="canProduce"
          :settings="props.settings"
          :settings-errors="props.settingsErrors"
          @update-settings="emit('update-settings', $event)"
          @reset-settings="emit('reset-settings')"
        />
      </div>
    </aside>
  </Transition>
</template>
