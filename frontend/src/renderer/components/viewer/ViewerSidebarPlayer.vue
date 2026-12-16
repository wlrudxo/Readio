<script setup lang="ts">
import { t } from "../../i18n";
import { hasElectron } from "../../lib/electronBridge";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import { Bookmark, Gauge, ListMusic, Moon, Pause, PictureInPicture2, Play, Repeat, Repeat1, RotateCcw, RotateCw, SkipBack, SkipForward, Volume2 } from "lucide-vue-next";
import type { SegmentAudioPlayerItem } from "../../types/playback";
import { useHoverTooltip } from "../../composables/useHoverTooltip";
import { openCompactWindow as requestOpenCompactWindow } from "../../lib/compactWindowBridge";
import { usePlaybackStore } from "../../store/playbackStore";

const props = defineProps<{
  bookId: string;
  bookTitle?: string | null;
  bookAuthor?: string | null;
  bookCoverUrl?: string | null;
  viewerFontFamily?: string | null;
  bookmarkedSegmentNos?: Set<number>;
  loadingBookmarks?: boolean;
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
  "select-tts-segment": [segmentNo: number | null];
  "update-playing-segment": [segmentNo: number | null];
  "toggle-bookmark": [segmentNo: number];
}>();

const { hideTooltip, showTooltip } = useHoverTooltip();
const playback = usePlaybackStore();
const {
  activeMedia,
  canPlay,
  continuousMode,
  currentSpeakerLabel,
  effectiveAudioLoadError,
  effectiveDurationSec,
  effectiveIsLoading,
  effectiveIsPlaying,
  effectivePlaybackMode,
  effectivePlaybackRate,
  effectiveProgressRatio,
  chapterElapsedLabel,
  chapterDurationLabel,
  bookRemainingLabel,
  compactSnapshot,
  playbackRestoreError,
  sleepChoice,
  sleepRemainingSec,
  effectiveVolume,
  nextSegment,
  previousSegment,
  selectedSegment,
} = storeToRefs(playback);

const unsubscribePlaybackHandlers = playback.setHandlers({
  onSelectSegment: (segmentNo) => emit("select-tts-segment", segmentNo),
  onPlayingSegment: (segmentNo) => emit("update-playing-segment", segmentNo),
  onToggleBookmark: (segmentNo) => emit("toggle-bookmark", segmentNo),
});

onBeforeUnmount(() => {
  unsubscribePlaybackHandlers();
});

const playbackModeLabel = computed(() => {
  if (effectivePlaybackMode.value === "repeat") return continuousMode.value ? t("sidebarPlayer.repeatChapter") : t("sidebarPlayer.repeatSentence");
  if (effectivePlaybackMode.value === "single") return continuousMode.value ? t("sidebarPlayer.playCurrentChapterOnly") : t("sidebarPlayer.playCurrentSentenceOnly");
  return t("sidebarPlayer.playNext");
});
const displayAudioError = computed(() => effectiveAudioLoadError.value || playbackRestoreError.value);

function handleSeekInput(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  const ratio = Number(target.value) / 1000;
  playback.seekByRatio(ratio);
}

function handleVolumeInput(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  effectiveVolume.value = Number(target.value) / 100;
}

function seekBySeconds(deltaSeconds: number) {
  playback.seekBySeconds(deltaSeconds);
}

const hasSelectedSegment = computed(() => Boolean(selectedSegment.value));
const showEmptySelectionState = computed(() => !continuousMode.value && !hasSelectedSegment.value);
const hasContinuousMedia = computed(() => Boolean(activeMedia.value));
const canPlaySelectedSegment = canPlay;
/** Speed, sleep timer and volume open as small panels above the action row, like Readio's sheets. */
const openPanel = ref<"speed" | "sleep" | "volume" | null>(null);
const playbackRates = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2];
const sleepOptions = [
  { value: "15", get label() { return t("sidebarPlayer.minutes15"); } }, { value: "30", get label() { return t("sidebarPlayer.minutes30"); } }, { value: "45", get label() { return t("sidebarPlayer.minutes45"); } },
  { value: "60", get label() { return t("sidebarPlayer.minutes60"); } }, { value: "chapter", get label() { return t("sidebarPlayer.chapterEnd"); } },
];
const sleepStatus = computed(() => {
  if (sleepChoice.value === "chapter") return t("sidebarPlayer.stopAtChapterEnd");
  if (sleepRemainingSec.value > 0) return t("sidebarPlayer.timerMinutes", Math.ceil(sleepRemainingSec.value / 60));
  return t("sidebarPlayer.off");
});

function togglePanel(panel: "speed" | "sleep" | "volume") {
  openPanel.value = openPanel.value === panel ? null : panel;
}

function chooseRate(rate: number) {
  effectivePlaybackRate.value = rate;
  openPanel.value = null;
}

function chooseSleep(choice: string) {
  playback.setSleepTimer(choice);
  openPanel.value = null;
}

function handlePlayToggle() {
  void playback.handlePlayToggle();
}

function selectPreviousSegment() {
  playback.selectPrevious();
}

function selectNextSegment() {
  playback.selectNext();
}

function togglePlayerMode() {
  playback.togglePlayerMode();
}

function cyclePlaybackMode() {
  playback.cyclePlaybackMode();
}

function openCompactWindow() {
  void requestOpenCompactWindow();
}

watch(
  () => [
    props.bookId,
    props.playbackAudioRevision,
    props.bookTitle,
    props.bookAuthor,
    props.bookCoverUrl,
    props.playbackPosition.chapterTitle,
    props.playbackPosition.segmentNo,
    props.playbackPosition.chapterPercentLabel,
    props.playbackPosition.documentPercentLabel,
    props.viewerFontFamily,
  ] as const,
  ([
    bookId,
    audioRevision,
    title,
    author,
    coverUrl,
    chapterTitle,
    segmentNo,
    chapterPercentLabel,
    documentPercentLabel,
    viewerFontFamily,
  ]) => {
    playback.setContext(
      bookId,
      audioRevision,
      title || "",
      author || null,
      coverUrl || null,
      chapterTitle || "",
      segmentNo,
      chapterPercentLabel || "",
      documentPercentLabel || "",
      viewerFontFamily || "",
    );
  },
  { immediate: true },
);

watch(
  () => [props.bookmarkedSegmentNos, props.loadingBookmarks] as const,
  ([bookmarkedSegmentNos, loadingBookmarks]) => {
    playback.setBookmarkContext(bookmarkedSegmentNos ?? new Set(), Boolean(loadingBookmarks));
  },
  { immediate: true },
);

watch(
  () => props.ttsSegments,
  (segments) => playback.setExternalItems(segments),
  { immediate: true },
);

</script>

<template>
  <section class="border-t border-border/50 bg-card/80 px-4 pb-4 pt-2">
    <div class="space-y-3">
      <div
        v-if="showEmptySelectionState"
        class="rounded-xl border border-dashed border-border/70 bg-card/80 px-3 py-7 text-center text-sm text-faint-foreground"
      >
        {{ t("sidebarPlayer.selectASegmentToPlay") }}
      </div>

      <div
        v-else-if="continuousMode && !hasContinuousMedia"
        class="rounded-xl border border-dashed border-border/70 bg-card/80 px-3 py-7 text-center text-sm text-faint-foreground"
      >
        {{ t("sidebarPlayer.noContinuousAudioAvailable") }}
      </div>

      <div
        v-else-if="continuousMode ? hasContinuousMedia : canPlaySelectedSegment"
        class="space-y-3"
      >
        <div class="space-y-3">
          <div class="flex items-center gap-3">
            <div class="min-w-0 flex-1">
              <p class="truncate text-sm font-bold text-foreground">{{ bookTitle || bookId }}</p>
              <p class="truncate text-[12px] text-muted-foreground">{{ playbackPosition.chapterTitle }}</p>
            </div>
            <span class="max-w-[6.5rem] shrink-0 truncate rounded-full bg-primary/10 px-2.5 py-1 text-[11px] font-semibold text-primary" :title="t('segmentsSection.speaker')">
              {{ currentSpeakerLabel }}
            </span>
          </div>

          <div>
            <input
              :aria-label="t('sidebarPlayer.playbackPosition')"
              class="player-range w-full"
              type="range"
              min="0"
              max="1000"
              :value="Math.round(effectiveProgressRatio * 1000)"
              :style="{ '--player-range-fill': `${Math.round(effectiveProgressRatio * 100)}%` }"
              :disabled="effectiveDurationSec <= 0"
              @input="handleSeekInput"
            >
            <div class="flex justify-between text-[11px] tabular-nums text-muted-foreground">
              <span>{{ chapterElapsedLabel }} / {{ chapterDurationLabel }}</span>
              <span :title="t('sidebarPlayer.timeLeftInBookAtCurrent')">-{{ bookRemainingLabel }}</span>
            </div>
          </div>

          <div class="flex items-center justify-center gap-2">
            <button type="button" class="player-control" :disabled="!previousSegment" :title="t('sidebarPlayer.previousSentence')" @click="selectPreviousSegment">
              <SkipBack :size="19" />
            </button>
            <button type="button" class="player-control player-skip-control" :title="t('sidebarPlayer.back10S')" @click="seekBySeconds(-10)">
              <RotateCcw :size="24" />
              <span class="player-skip-label">10</span>
            </button>
            <button
              type="button"
              class="player-control player-control-primary"
              :aria-label="effectiveIsPlaying ? t('sidebarPlayer.pause') : t('sidebarPlayer.play')"
              :disabled="effectiveIsLoading || !canPlay"
              @click="handlePlayToggle"
            >
              <Pause v-if="effectiveIsPlaying" :size="19" />
              <Play v-else :size="19" class="ml-0.5" />
            </button>
            <button type="button" class="player-control player-skip-control" :title="t('sidebarPlayer.forward10S')" @click="seekBySeconds(10)">
              <RotateCw :size="24" />
              <span class="player-skip-label">10</span>
            </button>
            <button type="button" class="player-control" :disabled="!nextSegment" :title="t('sidebarPlayer.nextSentence')" @click="selectNextSegment">
              <SkipForward :size="19" />
            </button>
          </div>

          <div class="relative border-t border-border/60 pt-2">
            <div v-if="openPanel" class="fixed inset-0 z-10" @click="openPanel = null" />
            <div
              v-if="openPanel"
              class="absolute bottom-full left-0 right-0 z-20 mb-2 rounded-xl border border-border/70 bg-card p-3 shadow-xl"
            >
              <template v-if="openPanel === 'speed'">
                <p class="mb-2 text-xs font-semibold text-soft-foreground">{{ t("sidebarPlayer.playbackSpeed") }}</p>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="rate in playbackRates"
                    :key="rate"
                    type="button"
                    class="player-chip"
                    :class="{ 'player-chip-active': Math.abs(effectivePlaybackRate - rate) < 0.001 }"
                    @click="chooseRate(rate)"
                  >
                    {{ rate.toFixed(1) }}×
                  </button>
                </div>
              </template>
              <template v-else-if="openPanel === 'sleep'">
                <p class="text-xs font-semibold text-soft-foreground">{{ t("sidebarPlayer.sleepTimer") }}</p>
                <p class="mb-2 text-[11px]" :class="sleepChoice === 'off' ? 'text-faint-foreground' : 'text-primary'">{{ sleepStatus }}</p>
                <div class="flex flex-wrap gap-1.5">
                  <button v-for="option in sleepOptions" :key="option.value" type="button" class="player-chip" @click="chooseSleep(option.value)">
                    {{ option.label }}
                  </button>
                </div>
                <button v-if="sleepChoice !== 'off'" type="button" class="mt-2 w-full rounded-lg border border-border/70 py-1.5 text-xs text-soft-foreground hover:bg-muted/60" @click="chooseSleep('off')">
                  {{ t("sidebarPlayer.cancelTimer") }}
                </button>
              </template>
              <template v-else>
                <p class="mb-2 text-xs font-semibold text-soft-foreground">{{ t("sidebarPlayer.volumePercent", Math.round(effectiveVolume * 100)) }}</p>
                <input
                  :aria-label="t('sidebarPlayer.volume')"
                  class="player-range player-volume-range w-full"
                  type="range"
                  min="0"
                  max="100"
                  :value="Math.round(effectiveVolume * 100)"
                  :style="{ '--player-range-fill': `${Math.round(effectiveVolume * 100)}%` }"
                  @input="handleVolumeInput"
                >
              </template>
            </div>

            <div class="flex items-center justify-between">
              <button type="button" class="player-action" :class="{ 'player-action-active': openPanel === 'speed' }" :title="t('sidebarPlayer.playbackSpeed')" @click="togglePanel('speed')">
                <Gauge :size="17" />
                <span class="text-[11px] font-semibold tabular-nums">{{ effectivePlaybackRate.toFixed(1) }}×</span>
              </button>
              <button
                type="button"
                class="player-action"
                :class="{ 'player-action-active': openPanel === 'sleep' || sleepChoice !== 'off' }"
                :title="t('sidebarPlayer.sleepStatus', sleepStatus)"
                @click="togglePanel('sleep')"
              >
                <Moon :size="17" />
                <span v-if="sleepRemainingSec > 0" class="text-[11px] tabular-nums">{{ t("sidebarPlayer.minutes", Math.ceil(sleepRemainingSec / 60)) }}</span>
              </button>
              <button
                type="button"
                class="player-action"
                :class="{ 'player-action-active': compactSnapshot.isBookmarked }"
                :disabled="!compactSnapshot.canBookmark || compactSnapshot.bookmarkLoading"
                :title="compactSnapshot.isBookmarked ? t('sidebarPlayer.removeBookmark') : t('sidebarPlayer.bookmark')"
                @click="playback.handleCompactCommand('toggle-bookmark')"
              >
                <Bookmark :size="17" :fill="compactSnapshot.isBookmarked ? 'currentColor' : 'none'" />
              </button>
              <button type="button" class="player-action" :class="{ 'player-action-active': openPanel === 'volume' }" :title="t('sidebarPlayer.volume')" @click="togglePanel('volume')">
                <Volume2 :size="17" />
              </button>
              <button
                type="button"
                class="player-action"
                :title="continuousMode ? t('sidebarPlayer.switchToSegmentPlayback') : t('sidebarPlayer.switchToContinuousPlayback')"
                @click="togglePlayerMode"
              >
                <span class="text-[11px] font-bold">{{ continuousMode ? t("sidebarPlayer.continuous") : t("libraryMetadataDialog.segments") }}</span>
              </button>
              <button
                type="button"
                class="player-action"
                :title="playbackModeLabel"
                @mouseenter="showTooltip($event, playbackModeLabel)"
                @mouseleave="hideTooltip"
                @click="cyclePlaybackMode"
              >
                <Repeat v-if="effectivePlaybackMode === 'repeat'" :size="17" />
                <ListMusic v-else-if="effectivePlaybackMode === 'continue'" :size="17" />
                <Repeat1 v-else :size="17" />
              </button>
              <button
                v-if="hasElectron"
                type="button"
                class="player-action"
                :title="t('app.miniPlayer')"
                @mouseenter="showTooltip($event, t('app.miniPlayer'))"
                @mouseleave="hideTooltip"
                @click="openCompactWindow"
              >
                <PictureInPicture2 :size="17" />
              </button>
            </div>
          </div>

          <p
            v-if="displayAudioError"
            class="rounded-lg bg-destructive-soft px-3 py-2 text-xs text-destructive"
          >
            {{ displayAudioError }}
          </p>
        </div>
      </div>

      <div
        v-else
        class="rounded-xl border border-border/60 bg-card/80 px-3 py-5 text-center text-sm text-faint-foreground"
      >
        {{ t("sidebarPlayer.noAudioGeneratedYet") }}
      </div>
    </div>
  </section>
</template>

<style scoped>
.player-control {
  display: inline-flex;
  width: 2.25rem;
  height: 2.25rem;
  align-items: center;
  justify-content: center;
  gap: 0.125rem;
  border-radius: 9999px;
  border: 1px solid var(--color-border);
  background: var(--color-card);
  color: var(--color-soft-foreground);
  box-shadow: 0 8px 18px rgb(15 23 42 / 0.06);
  transition: background-color 150ms ease, color 150ms ease, transform 150ms ease;
}

.player-control:hover:not(:disabled) {
  transform: translateY(-1px);
  color: var(--color-primary);
}

.player-control-primary {
  border-color: transparent;
  background: var(--color-primary);
  color: var(--color-primary-foreground);
  box-shadow: 0 8px 18px color-mix(in srgb, var(--color-primary) 24%, transparent);
}

.player-control-primary:hover:not(:disabled) {
  color: var(--color-primary-foreground);
  background: color-mix(in srgb, var(--color-primary) 88%, black);
}

.player-skip-control {
  position: relative;
  gap: 0;
}

.player-skip-label {
  position: absolute;
  left: 50%;
  top: 52%;
  transform: translate(-50%, -50%);
  font-size: 0.58rem;
  font-weight: 800;
  line-height: 1;
}

.player-action {
  display: inline-flex;
  height: 2rem;
  min-width: 2rem;
  align-items: center;
  justify-content: center;
  gap: 0.25rem;
  border-radius: 0.5rem;
  padding: 0 0.375rem;
  color: var(--color-muted-foreground);
  transition: background-color 150ms ease, color 150ms ease;
}

.player-action:hover:not(:disabled) {
  background: var(--color-muted);
  color: var(--color-primary);
}

.player-action-active {
  color: var(--color-primary);
}

.player-action:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.player-chip {
  border-radius: 9999px;
  border: 1px solid var(--color-border);
  padding: 0.25rem 0.625rem;
  font-size: 0.75rem;
  color: var(--color-soft-foreground);
  transition: border-color 150ms ease, color 150ms ease;
}

.player-chip:hover {
  border-color: color-mix(in srgb, var(--color-primary) 40%, transparent);
  color: var(--color-primary);
}

.player-chip-active {
  border-color: var(--color-primary);
  background: color-mix(in srgb, var(--color-primary) 10%, transparent);
  color: var(--color-primary);
  font-weight: 600;
}

.player-control:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.player-range {
  accent-color: var(--color-primary);
  height: 0.75rem;
  appearance: none;
  background: transparent;
  cursor: pointer;
}

.player-range::-webkit-slider-runnable-track {
  height: 0.2rem;
  border-radius: 9999px;
  background: linear-gradient(
    to right,
    var(--color-primary) 0%,
    var(--color-primary) var(--player-range-fill, 0%),
    var(--color-border) var(--player-range-fill, 0%),
    var(--color-border) 100%
  );
}

.player-range::-webkit-slider-thumb {
  width: 0.75rem;
  height: 0.75rem;
  margin-top: -0.275rem;
  appearance: none;
  border-radius: 9999px;
  background: var(--color-primary);
}

.player-range::-moz-range-track {
  height: 0.2rem;
  border-radius: 9999px;
  background: var(--color-border);
}

.player-range::-moz-range-progress {
  height: 0.2rem;
  border-radius: 9999px;
  background: var(--color-primary);
}

.player-range::-moz-range-thumb {
  width: 0.75rem;
  height: 0.75rem;
  border: 0;
  border-radius: 9999px;
  background: var(--color-primary);
}

.player-volume-range::-webkit-slider-thumb {
  border: 1px solid var(--color-border);
  background: var(--color-card);
  box-shadow: 0 1px 4px rgb(15 23 42 / 0.16);
}

.player-volume-range::-moz-range-thumb {
  border: 1px solid var(--color-border);
  background: var(--color-card);
  box-shadow: 0 1px 4px rgb(15 23 42 / 0.16);
}
</style>
