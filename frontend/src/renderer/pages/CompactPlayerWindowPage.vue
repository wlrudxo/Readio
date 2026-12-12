<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import {
  Bookmark,
  Gauge,
  Headphones,
  Minus,
  Moon,
  Pause,
  Pin,
  Play,
  RotateCcw,
  RotateCw,
  SkipBack,
  SkipForward,
  Volume2,
  X,
} from "lucide-vue-next";
import { invokeElectron, onElectron, sendElectron } from "../lib/electronBridge";
import type { PlaybackPanelViewModel } from "../types/playback";

const snapshot = ref<PlaybackPanelViewModel>({
  bookTitle: "Player",
  bookAuthor: null,
  coverUrl: null,
  viewerFontFamily: "",
  playbackModeLabel: "문장 재생",
  segmentLabel: "세그먼트 -",
  progressLabel: "챕터 - · 전체 -",
  chapterLabel: "본문",
  currentText: "재생할 문장을 선택하세요.",
  currentSegmentNo: null,
  currentSegmentUid: null,
  subtitleText: "",
  previousText: "",
  nextText: "",
  speakerLabel: "Narration",
  chapterTitle: "본문",
  topLine: "세그먼트 - · 챕터 - · 전체 -",
  timeLabel: "0:00 / 0:00",
  progressRatio: 0,
  isPlaying: false,
  isLoading: false,
  canPlay: false,
  currentTimeSec: 0,
  durationSec: 0,
  chapterTimeSec: 0,
  chapterDurationSec: 0,
  playbackRate: 1,
  volume: 1,
  canBookmark: false,
  isBookmarked: false,
  bookmarkLoading: false,
  bookRemainingLabel: "0:00",
  sleepChoice: "off",
  sleepRemainingSec: 0,
});
const alwaysOnTop = ref(true);
const snapshotReceivedAtMs = ref(0);
const clockNowMs = ref(0);
let clockRafId = 0;
let stopSnapshotListener = () => {};

/** Advances a snapshot time while playing so the clock runs smoothly between snapshots. */
function extrapolateTimeSec(baseTimeSec: number, durationSec: number) {
  if (!snapshot.value.isPlaying || durationSec <= 0 || snapshotReceivedAtMs.value <= 0) {
    return baseTimeSec;
  }
  const elapsedSec = Math.max(0, (clockNowMs.value - snapshotReceivedAtMs.value) / 1000);
  const rate = Math.max(0.5, Number(snapshot.value.playbackRate) || 1);
  return Math.min(durationSec, baseTimeSec + elapsedSec * rate);
}

const displayCurrentTimeSec = computed(() => extrapolateTimeSec(snapshot.value.currentTimeSec, snapshot.value.durationSec));
const displayProgressRatio = computed(() => {
  const durationSec = Math.max(0, Number(snapshot.value.durationSec) || 0);
  if (durationSec <= 0) return 0;
  return Math.max(0, Math.min(1, displayCurrentTimeSec.value / durationSec));
});
const progressPercent = computed(() => `${(displayProgressRatio.value * 100).toFixed(3)}%`);
const playbackRateLabel = computed(() => `${Number(snapshot.value.playbackRate || 1).toFixed(1)}×`);
// Like the sidebar player: the bar follows the playback scope, the clock shows chapter time.
const chapterTimeLabel = computed(() => formatClock(extrapolateTimeSec(snapshot.value.chapterTimeSec, snapshot.value.chapterDurationSec)));
const chapterDurationLabel = computed(() => formatClock(snapshot.value.chapterDurationSec));
const sentenceFontStyle = computed(() => {
  const fontFamily = String(snapshot.value.viewerFontFamily || "").trim();
  return fontFamily ? { fontFamily } : {};
});

/** Speed, sleep timer and volume open as small panels above the action row, like Readio's sheets. */
const openPanel = ref<"speed" | "sleep" | "volume" | null>(null);
const playbackRates = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2];
const sleepOptions = [
  { value: "15", label: "15분" }, { value: "30", label: "30분" }, { value: "45", label: "45분" },
  { value: "60", label: "60분" }, { value: "chapter", label: "현재 챕터 끝" },
];
const sleepStatus = computed(() => {
  if (snapshot.value.sleepChoice === "chapter") return "현재 챕터 끝에서 정지";
  if (snapshot.value.sleepRemainingSec > 0) return `${Math.ceil(snapshot.value.sleepRemainingSec / 60)}분 뒤 정지`;
  return "꺼짐";
});

/** `m:ss`, or `h:mm:ss` from an hour, like Readio. */
function formatClock(totalSeconds: number) {
  const safeSeconds = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const hours = Math.floor(safeSeconds / 3600);
  const minutes = Math.floor(safeSeconds / 60) % 60;
  const seconds = String(safeSeconds % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
}

function updateSnapshot(payload: PlaybackPanelViewModel) {
  snapshot.value = payload;
  snapshotReceivedAtMs.value = performance.now();
  clockNowMs.value = snapshotReceivedAtMs.value;
}

function sendCommand(command: string) {
  sendElectron("compact-window:command", command);
}

function handleSeekInput(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  sendElectron("compact-window:command", {
    command: "seek-ratio",
    ratio: Number(target.value) / 1000,
  });
}

function handleVolumeInput(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  sendElectron("compact-window:command", {
    command: "volume",
    value: Number(target.value) / 100,
  });
}

function togglePanel(panel: "speed" | "sleep" | "volume") {
  openPanel.value = openPanel.value === panel ? null : panel;
}

function chooseRate(rate: number) {
  sendElectron("compact-window:command", { command: "rate", value: rate });
  openPanel.value = null;
}

function chooseSleep(choice: string) {
  sendElectron("compact-window:command", { command: "sleep", choice });
  openPanel.value = null;
}

async function toggleAlwaysOnTop() {
  alwaysOnTop.value = await invokeElectron<boolean>("compact-window:toggle-always-on-top");
}

function minimizeWindow() {
  void invokeElectron("window:minimize");
}

function closeWindow() {
  void invokeElectron("window:close");
}

function stopClockLoop() {
  if (!clockRafId) return;
  window.cancelAnimationFrame(clockRafId);
  clockRafId = 0;
}

function startClockLoop() {
  stopClockLoop();
  const tick = () => {
    clockNowMs.value = performance.now();
    clockRafId = window.requestAnimationFrame(tick);
  };
  clockRafId = window.requestAnimationFrame(tick);
}

onMounted(async () => {
  clockNowMs.value = performance.now();
  startClockLoop();
  stopSnapshotListener = onElectron("playback:state", updateSnapshot);
  alwaysOnTop.value = await invokeElectron<boolean>("compact-window:is-always-on-top");
  sendElectron("compact-window:request-state");
});

onBeforeUnmount(() => {
  stopClockLoop();
  stopSnapshotListener();
});
</script>

<template>
  <main class="compact-window">
    <header class="compact-titlebar">
      <div class="min-w-0 flex-1">
        <p class="truncate text-[14px] font-bold leading-tight text-foreground">{{ snapshot.bookTitle }}</p>
        <p class="mt-0.5 truncate text-[11px] text-muted-foreground">{{ snapshot.chapterLabel }}</p>
      </div>
      <span class="speaker-pill" title="화자">{{ snapshot.speakerLabel }}</span>
      <div class="flex items-center gap-0.5">
        <button
          type="button"
          class="window-button"
          :class="{ active: alwaysOnTop }"
          title="항상 위"
          @click="toggleAlwaysOnTop"
        >
          <Pin :size="13" />
        </button>
        <button type="button" class="window-button" title="최소화" @click="minimizeWindow">
          <Minus :size="13" />
        </button>
        <button type="button" class="window-button" title="닫기" @click="closeWindow">
          <X :size="13" />
        </button>
      </div>
    </header>

    <section class="transcript" :style="sentenceFontStyle">
      <button
        type="button"
        class="transcript-line neighbor"
        :disabled="!snapshot.previousText"
        title="이전 세그먼트로 이동"
        @click="sendCommand('select-previous-text')"
      >
        <p class="line-clamp-2">{{ snapshot.previousText }}</p>
      </button>
      <div class="transcript-line active">
        <p class="line-clamp-4">{{ snapshot.currentText }}</p>
      </div>
      <button
        type="button"
        class="transcript-line neighbor"
        :disabled="!snapshot.nextText"
        title="다음 세그먼트로 이동"
        @click="sendCommand('select-next-text')"
      >
        <p class="line-clamp-2">{{ snapshot.nextText }}</p>
      </button>
    </section>

    <section class="player-panel">
      <div class="panel-divider" />
      <input
        aria-label="재생 위치"
        class="compact-range"
        type="range"
        min="0"
        max="1000"
        :value="Math.round(displayProgressRatio * 1000)"
        :style="{ '--compact-range-fill': progressPercent }"
        :disabled="snapshot.durationSec <= 0"
        @input="handleSeekInput"
      >
      <div class="time-row">
        <span>{{ chapterTimeLabel }} / {{ chapterDurationLabel }}</span>
        <span title="책 전체 남은 시간(배속 반영)">-{{ snapshot.bookRemainingLabel }}</span>
      </div>

      <div class="control-row">
        <button type="button" class="transport-button" title="이전 문장" @click="sendCommand('previous')">
          <SkipBack :size="22" />
        </button>
        <button type="button" class="transport-button skip-button" title="10초 뒤로" @click="sendCommand('seek-back')">
          <RotateCcw :size="34" :stroke-width="1.75" />
          <span class="skip-label">10</span>
        </button>
        <button
          type="button"
          class="play-button"
          :disabled="snapshot.isLoading || !snapshot.canPlay || snapshot.durationSec <= 0"
          :aria-label="snapshot.isPlaying ? '일시정지' : '재생'"
          @click="sendCommand('toggle')"
        >
          <Pause v-if="snapshot.isPlaying" :size="26" fill="currentColor" />
          <Play v-else :size="26" fill="currentColor" class="ml-0.5" />
        </button>
        <button type="button" class="transport-button skip-button" title="10초 앞으로" @click="sendCommand('seek-forward')">
          <RotateCw :size="34" :stroke-width="1.75" />
          <span class="skip-label">10</span>
        </button>
        <button type="button" class="transport-button" title="다음 문장" @click="sendCommand('next')">
          <SkipForward :size="22" />
        </button>
      </div>

      <div class="relative">
        <div v-if="openPanel" class="fixed inset-0 z-10" @click="openPanel = null" />
        <div v-if="openPanel" class="action-panel">
          <template v-if="openPanel === 'speed'">
            <p class="mb-2 text-xs font-semibold text-soft-foreground">재생 속도</p>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="rate in playbackRates"
                :key="rate"
                type="button"
                class="player-chip"
                :class="{ 'player-chip-active': Math.abs(snapshot.playbackRate - rate) < 0.001 }"
                @click="chooseRate(rate)"
              >
                {{ rate.toFixed(1) }}×
              </button>
            </div>
          </template>
          <template v-else-if="openPanel === 'sleep'">
            <p class="text-xs font-semibold text-soft-foreground">취침 타이머</p>
            <p class="mb-2 text-[11px]" :class="snapshot.sleepChoice === 'off' ? 'text-faint-foreground' : 'text-primary'">{{ sleepStatus }}</p>
            <div class="flex flex-wrap gap-1.5">
              <button v-for="option in sleepOptions" :key="option.value" type="button" class="player-chip" @click="chooseSleep(option.value)">
                {{ option.label }}
              </button>
            </div>
            <button v-if="snapshot.sleepChoice !== 'off'" type="button" class="mt-2 w-full rounded-lg border border-border/70 py-1.5 text-xs text-soft-foreground hover:bg-muted/60" @click="chooseSleep('off')">
              타이머 끄기
            </button>
          </template>
          <template v-else>
            <p class="mb-2 text-xs font-semibold text-soft-foreground">음량 · {{ Math.round(snapshot.volume * 100) }}%</p>
            <input
              aria-label="음량"
              class="compact-range"
              type="range"
              min="0"
              max="100"
              :value="Math.round(snapshot.volume * 100)"
              :style="{ '--compact-range-fill': `${Math.round(snapshot.volume * 100)}%` }"
              @input="handleVolumeInput"
            >
          </template>
        </div>

        <div class="action-row">
          <button type="button" class="player-action" :class="{ active: openPanel === 'speed' }" title="재생 속도" @click="togglePanel('speed')">
            <Gauge :size="20" />
            <span class="tabular-nums">{{ playbackRateLabel }}</span>
          </button>
          <button
            type="button"
            class="player-action"
            :class="{ active: openPanel === 'sleep' || snapshot.sleepChoice !== 'off' }"
            :title="`취침 타이머 · ${sleepStatus}`"
            @click="togglePanel('sleep')"
          >
            <Moon :size="20" />
            <span v-if="snapshot.sleepRemainingSec > 0" class="tabular-nums">{{ Math.ceil(snapshot.sleepRemainingSec / 60) }}분</span>
          </button>
          <button
            type="button"
            class="player-action"
            :class="{ active: snapshot.isBookmarked }"
            :disabled="!snapshot.canBookmark || snapshot.bookmarkLoading"
            :title="snapshot.isBookmarked ? '북마크 해제' : '북마크'"
            @click="sendCommand('toggle-bookmark')"
          >
            <Bookmark :size="20" :fill="snapshot.isBookmarked ? 'currentColor' : 'none'" />
          </button>
          <button type="button" class="player-action" :class="{ active: openPanel === 'volume' }" title="음량" @click="togglePanel('volume')">
            <Volume2 :size="20" />
          </button>
          <button type="button" class="player-action" title="재생 방식 전환" @click="sendCommand('toggle-mode')">
            <Headphones :size="20" />
            <span>{{ snapshot.playbackModeLabel }}</span>
          </button>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.compact-window {
  display: flex;
  height: 100vh;
  flex-direction: column;
  overflow: hidden;
  background: var(--color-background);
  color: var(--color-foreground);
  user-select: none;
}

.compact-titlebar {
  display: flex;
  height: 3rem;
  flex: 0 0 auto;
  align-items: center;
  gap: 0.5rem;
  padding: 0 0.45rem 0 1.25rem;
  -webkit-app-region: drag;
}

.compact-titlebar button {
  -webkit-app-region: no-drag;
}

.window-button {
  display: inline-flex;
  width: 2rem;
  height: 2rem;
  align-items: center;
  justify-content: center;
  border-radius: 0.375rem;
  color: var(--color-muted-foreground);
  transition: background 120ms ease, color 120ms ease;
}

.window-button:hover,
.window-button.active {
  background: color-mix(in srgb, var(--color-card) 70%, transparent);
  color: var(--color-primary);
}

.speaker-pill {
  max-width: 7rem;
  flex-shrink: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border-radius: 999px;
  background: color-mix(in srgb, var(--color-primary) 10%, transparent);
  padding: 0.2rem 0.6rem;
  color: var(--color-primary);
  font-size: 0.7rem;
  font-weight: 600;
}

.transcript {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  justify-content: center;
  gap: 0.6rem;
  overflow: hidden;
  padding: 0.25rem 0;
}

.transcript-line {
  width: 100%;
  padding: 0 1.25rem;
  text-align: left;
  line-height: 1.55;
}

.transcript-line.neighbor {
  color: var(--color-muted-foreground);
  font-size: 0.82rem;
  transition: color 120ms ease;
}

.transcript-line.neighbor:hover:not(:disabled) {
  color: var(--color-foreground);
}

.transcript-line.neighbor:disabled {
  cursor: default;
}

/* The playing sentence: ink color with an accent bar at the margin, like Readio's transcript. */
.transcript-line.active {
  color: var(--color-foreground);
  font-size: 0.95rem;
  box-shadow: inset 3px 0 0 var(--color-primary);
}

.player-panel {
  flex: 0 0 auto;
  padding: 0 1.25rem 0.35rem;
}

.panel-divider {
  margin-bottom: 0.45rem;
  border-top: 1px solid var(--color-border);
}

.compact-range {
  width: 100%;
  height: 1rem;
  appearance: none;
  background: transparent;
  cursor: pointer;
}

.compact-range:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.compact-range::-webkit-slider-runnable-track {
  height: 0.25rem;
  border-radius: 999px;
  background: linear-gradient(
    to right,
    var(--color-primary) 0%,
    var(--color-primary) var(--compact-range-fill, 0%),
    var(--color-border) var(--compact-range-fill, 0%),
    var(--color-border) 100%
  );
}

.compact-range::-webkit-slider-thumb {
  width: 1rem;
  height: 1rem;
  margin-top: -0.375rem;
  appearance: none;
  border-radius: 999px;
  background: var(--color-primary);
}

.time-row {
  display: flex;
  justify-content: space-between;
  margin-top: 0.2rem;
  color: var(--color-muted-foreground);
  font-size: 0.75rem;
  font-variant-numeric: tabular-nums;
}

.control-row {
  display: flex;
  align-items: center;
  justify-content: space-evenly;
  margin-top: 0.3rem;
}

.transport-button {
  display: inline-flex;
  width: 3rem;
  height: 3rem;
  align-items: center;
  justify-content: center;
  border-radius: 999px;
  color: var(--color-foreground);
  transition: background 120ms ease, color 120ms ease;
}

.transport-button:hover {
  background: var(--color-muted);
  color: var(--color-primary);
}

.skip-button {
  position: relative;
}

.skip-label {
  position: absolute;
  left: 50%;
  top: 54%;
  transform: translate(-50%, -50%);
  font-size: 0.66rem;
  font-weight: 800;
  line-height: 1;
}

.play-button {
  display: inline-flex;
  width: 3.5rem;
  height: 3.5rem;
  align-items: center;
  justify-content: center;
  border-radius: 1.125rem;
  background: var(--color-primary);
  color: var(--color-primary-foreground);
}

.play-button:hover:not(:disabled) {
  background: color-mix(in srgb, var(--color-primary) 88%, black);
}

.play-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.action-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 0.25rem;
  margin-top: 0.3rem;
}

.player-action {
  display: inline-flex;
  min-width: 0;
  height: 2.75rem;
  align-items: center;
  justify-content: center;
  gap: 0.35rem;
  border-radius: 0.75rem;
  color: var(--color-muted-foreground);
  font-size: 0.8rem;
  white-space: nowrap;
  transition: background 120ms ease, color 120ms ease;
}

.player-action:hover:not(:disabled) {
  background: var(--color-muted);
  color: var(--color-primary);
}

.player-action.active {
  color: var(--color-primary);
}

.player-action:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.action-panel {
  position: absolute;
  bottom: 100%;
  left: 0;
  right: 0;
  z-index: 20;
  margin-bottom: 0.5rem;
  border: 1px solid color-mix(in srgb, var(--color-border) 70%, transparent);
  border-radius: 0.75rem;
  background: var(--color-card);
  padding: 0.75rem;
  box-shadow: 0 20px 25px -5px rgb(0 0 0 / 10%), 0 8px 10px -6px rgb(0 0 0 / 10%);
}

.player-chip {
  border-radius: 999px;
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
</style>
