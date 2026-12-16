import { t } from "../i18n";
import { computed, nextTick, ref, watch } from "vue";
import { defineStore } from "pinia";

import { choosePosition, getListeningRecord, loadListeningState, saveListeningRecord, sharedBookId, syncListeningState, type PositionConflict } from "../lib/listeningState";
import { useAppSettingsStore } from "./appSettingsStore";
import {
  getAppConfig,
  patchAppConfig,
  type AppConfigPlayerSettings,
  type PlaybackItem,
} from "../lib/api";
import {
  getStoredPlaybackPosition,
  writeStoredPlaybackPosition,
  type StoredPlaybackPosition,
} from "../lib/playbackPositionStorage";
import {
  initializeCompactPlaybackBridge,
  publishCompactPlaybackSnapshot,
} from "../lib/compactPlaybackBridge";
import { normalizeViewerSegmentNo } from "../lib/readerLocation";
import { useTimelineAudioPlayer } from "../composables/useTimelineAudioPlayer";
import type {
  CompactPlaybackCommandPayload,
  PlaybackAdvanceMode,
  PlaybackPanelViewModel,
  SegmentAudioPlayerItem,
} from "../types/playback";

function getSegmentNo(item: { segment_no?: number | null } | null | undefined) {
  return normalizeViewerSegmentNo(item?.segment_no);
}

function normalizePlayerSettings(raw?: Partial<AppConfigPlayerSettings> | null): AppConfigPlayerSettings {
  const mode = raw?.mode === "continuous" ? "continuous" : "segment";
  const playbackMode =
    raw?.playbackMode === "single" || raw?.playbackMode === "continue" || raw?.playbackMode === "repeat"
      ? raw.playbackMode
      : "continue";
  return {
    mode,
    playbackRate: Math.max(0.5, Math.min(2, Number(raw?.playbackRate) || 1)),
    volume: Math.max(0, Math.min(1, Number(raw?.volume ?? 1))),
    playbackMode,
    timeDisplayMode: raw?.timeDisplayMode === "remaining" ? "remaining" : "elapsed",
  };
}

export const usePlaybackStore = defineStore("playback", () => {
  const appSettingsStore = useAppSettingsStore();
  const bookId = ref("");
  const bookTitle = ref("");
  const bookAuthor = ref<string | null>(null);
  const bookCoverUrl = ref<string | null>(null);
  const contextChapterTitle = ref("");
  const contextSegmentNo = ref<number | null>(null);
  const contextChapterProgressLabel = ref("");
  const contextDocumentProgressLabel = ref("");
  const viewerFontFamily = ref("");
  const audioRevision = ref(0);
  const externalItems = ref<PlaybackItem[]>([]);
  const selectedSegmentNo = ref<number | null>(null);
  const bookmarkedSegmentNos = ref<Set<number>>(new Set());
  const bookmarkLoading = ref(false);
  const continuousMode = ref(false);
  const timeDisplayMode = ref<"elapsed" | "remaining">("elapsed");
  let applyingPlayerSettings = false;
  let playerDefaults = normalizePlayerSettings();
  let loadingPlayerDefaults: Promise<void> | null = null;
  const playbackRestoreError = ref("");
  const blockedRestoreBooks = new Set<string>();
  const sleepChoice = ref("off");
  const sleepRemainingSec = ref(0);
  const stopAfterChapterUid = ref<string | null>(null);
  let sleepInterval: ReturnType<typeof window.setInterval> | null = null;
  function setSleepTimer(choice: string) {
    if (sleepInterval !== null) window.clearInterval(sleepInterval);
    sleepInterval = null;
    sleepChoice.value = choice;
    sleepRemainingSec.value = 0;
    stopAfterChapterUid.value = choice === "chapter" ? timelinePlayer.activeMedia.value?.chapter_uid ?? null : null;
    if (choice === "off" || choice === "chapter") return;
    const deadline = Date.now() + Number(choice) * 60_000;
    sleepRemainingSec.value = Number(choice) * 60;
    sleepInterval = window.setInterval(() => {
      sleepRemainingSec.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      if (sleepRemainingSec.value === 0) { timelinePlayer.pause(); setSleepTimer("off"); }
    }, 1000);
  }
  let selectSegmentHandler: ((segmentNo: number | null) => void) | null = null;
  let playingSegmentHandler: ((segmentNo: number | null) => void) | null = null;
  let toggleBookmarkHandler: ((segmentNo: number) => void | Promise<void>) | null = null;
  let playbackPositionPersistTimer: ReturnType<typeof window.setTimeout> | null = null;
  let pendingPlaybackPositionRestore: {
    bookId: string;
    position: StoredPlaybackPosition;
    resume: boolean;
    seeking: boolean;
  } | null = null;
  let pausingForChoice = false;
  const restoredPlaybackPositionBookIds = new Set<string>();
  // A book revisit or a new player action supersedes earlier async continuations.
  let playbackIntentGeneration = 0;
  // Only playback and player seeks move the saved position; viewer/TOC selection does not.
  let playbackPositionMoved = false;

  const ttsSettings = computed(() => appSettingsStore.appSettings.tts);
  const items = computed(() => externalItems.value);
  const selectedSegment = computed<PlaybackItem | null>(() => {
    if (selectedSegmentNo.value === null) return null;
    return items.value.find((item) => getSegmentNo(item) === selectedSegmentNo.value) ?? null;
  });
  function toSegmentAudioPlayerItem(item: PlaybackItem): SegmentAudioPlayerItem {
    return {
      ...item,
      segment_no: getSegmentNo(item) ?? undefined,
      audio_segment_path: item.audio_url || item.audio_segment_path || null,
    };
  }

  const selectedSegmentForPlayer = computed<SegmentAudioPlayerItem | null>(() =>
    selectedSegment.value ? toSegmentAudioPlayerItem(selectedSegment.value) : null,
  );

  function emitSelectSegment(segmentNo: number | null) {
    selectedSegmentNo.value = segmentNo;
    selectSegmentHandler?.(segmentNo);
  }

  function seekToSelectedSegment(segmentNo: number | null) {
    if (segmentNo === null) return;
    if (timelinePlayer.isPlaying.value && currentSegmentNo.value === segmentNo) return;
    void timelinePlayer.seekToSegment(segmentNo);
  }

  function selectPlaybackSegment(segmentNo: number | null) {
    cancelPendingPlaybackPositionRestore();
    selectedSegmentNo.value = segmentNo;
    seekToSelectedSegment(segmentNo);
    selectSegmentHandler?.(segmentNo);
  }

  function emitPlayingSegment(segmentNo: number | null) {
    playingSegmentHandler?.(segmentNo);
  }

  const timelinePlayer = useTimelineAudioPlayer({
    audioRevision,
    bookId,
    stopAfterChapterUid,
    onChapterSleepEnd: () => setSleepTimer("off"),
    playbackScope: computed(() => continuousMode.value ? "continuous" : "segment"),
    selectedSegment: selectedSegmentForPlayer,
    ttsSettings,
    onSelectSegment: emitSelectSegment,
    onPlayingSegmentChange: emitPlayingSegment,
  });

  const currentTimelineItem = computed(() => {
    const segmentNo = currentSegmentNo.value ?? selectedSegmentNo.value;
    if (segmentNo === null) return null;
    return timelinePlayer.activeMedia.value?.items.find((item) => getSegmentNo(item) === segmentNo) ??
      items.value.find((item) => getSegmentNo(item) === segmentNo) ??
      null;
  });
  const segmentStartSec = computed(() => Math.max(0, Number(currentTimelineItem.value?.start_ms ?? 0) / 1000));
  const segmentEndSec = computed(() => {
    const endSec = Number(currentTimelineItem.value?.end_ms ?? 0) / 1000;
    if (Number.isFinite(endSec) && endSec > segmentStartSec.value) return endSec;
    const durationSec = Number(currentTimelineItem.value?.duration_ms ?? 0) / 1000;
    return Number.isFinite(durationSec) && durationSec > 0
      ? segmentStartSec.value + durationSec
      : segmentStartSec.value;
  });
  const segmentDurationSec = computed(() => Math.max(0, segmentEndSec.value - segmentStartSec.value));
  const segmentRelativeTimeSec = computed(() => {
    if (segmentDurationSec.value <= 0) return 0;
    return Math.max(0, Math.min(segmentDurationSec.value, timelinePlayer.currentTimeSec.value - segmentStartSec.value));
  });
  const effectiveCurrentTimeSec = computed(() =>
    continuousMode.value ? timelinePlayer.currentTimeSec.value : segmentRelativeTimeSec.value,
  );
  const effectiveDurationSec = computed(() =>
    continuousMode.value ? timelinePlayer.durationSec.value : segmentDurationSec.value,
  );
  const effectiveIsPlaying = computed(() => timelinePlayer.isPlaying.value);
  const effectiveIsLoading = computed(() =>
    timelinePlayer.isLoading.value || timelinePlayer.loadingMediaItems.value,
  );
  const effectiveProgressRatio = computed(() =>
    effectiveDurationSec.value <= 0 ? 0 : Math.max(0, Math.min(1, effectiveCurrentTimeSec.value / effectiveDurationSec.value)),
  );
  const effectiveAudioLoadError = computed(() =>
    timelinePlayer.audioLoadError.value || timelinePlayer.mediaItemsError.value,
  );
  const effectivePlaybackRate = computed({
    get: () => timelinePlayer.playbackRate.value,
    set: (value: number) => {
      const normalized = Math.max(0.5, Math.min(2, Number(value) || 1));
      timelinePlayer.playbackRate.value = normalized;
    },
  });
  const effectiveVolume = computed({
    get: () => timelinePlayer.volume.value,
    set: (value: number) => {
      const normalized = Math.max(0, Math.min(1, Number(value) || 0));
      timelinePlayer.volume.value = normalized;
    },
  });
  const effectivePlaybackMode = computed({
    get: () => timelinePlayer.playbackMode.value,
    set: (value: PlaybackAdvanceMode) => {
      timelinePlayer.playbackMode.value = value;
    },
  });
  const currentItem = computed(() => {
    const segmentNo = timelinePlayer.currentItemSegmentNo.value ?? selectedSegmentNo.value;
    return segmentNo === null ? null : items.value.find((item) => getSegmentNo(item) === segmentNo) ?? null;
  });
  // The sentence the player shows: the playing or player-selected sentence, else the viewer's
  // playback position (its selected or visible sentence), so a paused player keeps its place.
  const displayItem = computed(() => currentItem.value
    ?? (contextSegmentNo.value === null ? null : items.value.find((item) => getSegmentNo(item) === contextSegmentNo.value) ?? null));
  const displayItemIndex = computed(() => {
    const segmentNo = getSegmentNo(displayItem.value);
    return segmentNo === null ? -1 : items.value.findIndex((item) => getSegmentNo(item) === segmentNo);
  });
  const currentSegmentNo = computed(() => getSegmentNo(currentItem.value));
  const currentSegmentUid = computed(() => String(currentItem.value?.segment_uid || "").trim() || null);
  const previousItem = computed(() => {
    const index = displayItemIndex.value;
    return index > 0 ? items.value[index - 1] : null;
  });
  const nextItem = computed(() => {
    const index = displayItemIndex.value;
    return index >= 0 && index < items.value.length - 1 ? items.value[index + 1] : null;
  });
  const playableItems = computed(() =>
    items.value
      .filter((item) => Boolean(item.has_segment_audio && (item.audio_url || item.audio_segment_path)))
      .sort((left, right) => (getSegmentNo(left) ?? 0) - (getSegmentNo(right) ?? 0)),
  );
  const currentPlayableIndex = computed(() => {
    const segmentNo = getSegmentNo(currentItem.value ?? selectedSegment.value);
    if (segmentNo === null) return -1;
    return playableItems.value.findIndex((item) => getSegmentNo(item) === segmentNo);
  });
  const previousPlayableItem = computed(() => {
    const index = currentPlayableIndex.value;
    return index > 0 ? playableItems.value[index - 1] : null;
  });
  const nextPlayableItem = computed(() => {
    const index = currentPlayableIndex.value;
    return index >= 0 && index < playableItems.value.length - 1 ? playableItems.value[index + 1] : null;
  });
  function selectTextNeighbor(direction: "previous" | "next") {
    playbackPositionMoved = true;
    selectPlaybackSegment(getSegmentNo(direction === "previous" ? previousItem.value : nextItem.value));
  }
  const currentSpeakerLabel = computed(() => displayItem.value?.speaker_label || displayItem.value?.speaker_name || displayItem.value?.speaker || t("playback.narration"));
  const playbackTopLine = computed(() => {
    const item = displayItem.value;
    const segmentLabel = item?.segment_no ? t("tocSidebar.segmentNumber", item.segment_no) : t("compactPlayerWindow.segment");
    const chapterProgress = item?.chapter?.progress_label || contextChapterProgressLabel.value || "-";
    const documentProgress = item?.document?.progress_label || contextDocumentProgressLabel.value || "-";
    return t("playback.progress", segmentLabel, chapterProgress, documentProgress);
  });
  const segmentLabel = computed(() => {
    const item = displayItem.value;
    return item?.segment_no ? t("tocSidebar.segmentNumber", item.segment_no) : t("compactPlayerWindow.segment");
  });
  const progressLabel = computed(() => {
    const item = displayItem.value;
    const chapterProgressLabel = item?.chapter?.progress_label || contextChapterProgressLabel.value;
    const documentProgressLabel = item?.document?.progress_label || contextDocumentProgressLabel.value;
    const chapterProgress = chapterProgressLabel ? t("tocSidebar.chapterNumber", chapterProgressLabel) : t("playback.chapter");
    const documentProgress = documentProgressLabel ? t("voiceSourceTestTab.total", documentProgressLabel) : t("playback.book");
    return `${chapterProgress} · ${documentProgress}`;
  });
  const currentChapterTitle = computed(() =>
    displayItem.value?.chapter?.title || contextChapterTitle.value || bookTitle.value || t("packageExport.text"),
  );
  const effectiveTimeLabel = computed(() => {
    if (timeDisplayMode.value === "remaining") {
      return `-${formatClock(Math.max(0, effectiveDurationSec.value - effectiveCurrentTimeSec.value))}`;
    }
    return `${formatClock(effectiveCurrentTimeSec.value)} / ${formatClock(effectiveDurationSec.value)}`;
  });
  const canPlay = computed(() => selectedSegmentNo.value === null
    ? Boolean(timelinePlayer.activeMedia.value)
    : timelinePlayer.canPlaySegment(selectedSegmentNo.value));
  const bookRemainingLabel = computed(() => {
    const chapters = new Map<string, number>();
    for (const media of timelinePlayer.mediaItems.value) chapters.set(media.chapter_uid!, Math.max(chapters.get(media.chapter_uid!) ?? 0, media.chapter_end_ms / 1000));
    let remaining = 0;
    let reached = false;
    for (const [uid, duration] of chapters) {
      if (uid === timelinePlayer.activeMedia.value?.chapter_uid) { reached = true; remaining += duration - timelinePlayer.currentTimeSec.value; }
      else if (reached) remaining += duration;
    }
    return formatClock(remaining / effectivePlaybackRate.value);
  });
  const compactSnapshot = computed<PlaybackPanelViewModel>(() => ({
    bookTitle: bookTitle.value || t("app.miniPlayer"),
    bookAuthor: bookAuthor.value,
    coverUrl: bookCoverUrl.value,
    currentSegmentNo: currentSegmentNo.value,
    currentSegmentUid: currentSegmentUid.value,
    viewerFontFamily: viewerFontFamily.value,
    playbackModeLabel: continuousMode.value ? t("playback.continuousPlayback") : t("compactPlayerWindow.sentencePlayback"),
    segmentLabel: segmentLabel.value,
    progressLabel: progressLabel.value,
    chapterLabel: currentChapterTitle.value,
    currentText: displayItem.value?.text || t("compactPlayerWindow.selectASentenceToPlay"),
    subtitleText: displayItem.value?.tts_text || displayItem.value?.chapter?.title || currentChapterTitle.value,
    previousText: previousItem.value?.text || "",
    nextText: nextItem.value?.text || "",
    speakerLabel: currentSpeakerLabel.value,
    chapterTitle: currentChapterTitle.value,
    topLine: playbackTopLine.value,
    timeLabel: effectiveTimeLabel.value,
    progressRatio: effectiveProgressRatio.value,
    isPlaying: effectiveIsPlaying.value,
    isLoading: effectiveIsLoading.value,
    canPlay: canPlay.value,
    currentTimeSec: effectiveCurrentTimeSec.value,
    durationSec: effectiveDurationSec.value,
    chapterTimeSec: timelinePlayer.currentTimeSec.value,
    chapterDurationSec: timelinePlayer.durationSec.value,
    playbackRate: effectivePlaybackRate.value,
    volume: effectiveVolume.value,
    canBookmark: Boolean(bookId.value && currentSegmentNo.value !== null && currentSegmentUid.value),
    isBookmarked: currentSegmentNo.value !== null && bookmarkedSegmentNos.value.has(currentSegmentNo.value),
    bookmarkLoading: bookmarkLoading.value,
    bookRemainingLabel: bookRemainingLabel.value,
    sleepChoice: sleepChoice.value,
    sleepRemainingSec: sleepRemainingSec.value,
  }));

  function setHandlers(handlers: {
    onSelectSegment?: (segmentNo: number | null) => void;
    onPlayingSegment?: (segmentNo: number | null) => void;
    onToggleBookmark?: (segmentNo: number) => void | Promise<void>;
  }) {
    const nextSelectSegmentHandler = handlers.onSelectSegment ?? null;
    const nextPlayingSegmentHandler = handlers.onPlayingSegment ?? null;
    const nextToggleBookmarkHandler = handlers.onToggleBookmark ?? null;
    selectSegmentHandler = nextSelectSegmentHandler;
    playingSegmentHandler = nextPlayingSegmentHandler;
    toggleBookmarkHandler = nextToggleBookmarkHandler;
    return () => {
      if (selectSegmentHandler === nextSelectSegmentHandler) {
        selectSegmentHandler = null;
      }
      if (playingSegmentHandler === nextPlayingSegmentHandler) {
        playingSegmentHandler = null;
      }
      if (toggleBookmarkHandler === nextToggleBookmarkHandler) {
        toggleBookmarkHandler = null;
      }
    };
  }

  function setBookmarkContext(nextBookmarkedSegmentNos: Set<number>, nextBookmarkLoading = false) {
    bookmarkedSegmentNos.value = new Set(
      Array.from(nextBookmarkedSegmentNos || [])
        .map((segmentNo) => Number(segmentNo))
        .filter(Number.isFinite),
    );
    bookmarkLoading.value = nextBookmarkLoading;
  }

  function setContext(
    nextBookId: string,
    nextAudioRevision: number,
    nextBookTitle = "",
    nextBookAuthor: string | null = null,
    nextBookCoverUrl: string | null = null,
    nextChapterTitle = "",
    nextPositionSegmentNo: number | null = null,
    nextChapterProgressLabel = "",
    nextDocumentProgressLabel = "",
    nextViewerFontFamily = "",
  ) {
    if (bookId.value !== nextBookId) {
      persistPlaybackPositionNow();
      playbackIntentGeneration += 1;
      playbackPositionMoved = false;
      setSleepTimer("off");
      playbackRestoreError.value = "";
      pendingPlaybackPositionRestore = null;
      restoredPlaybackPositionBookIds.delete(nextBookId);
      void loadBookPlayerSettings(nextBookId);
      selectedSegmentNo.value = null;
      externalItems.value = [];
    }
    bookId.value = nextBookId;
    bookTitle.value = nextBookTitle;
    bookAuthor.value = nextBookAuthor;
    bookCoverUrl.value = nextBookCoverUrl;
    contextChapterTitle.value = nextChapterTitle;
    contextSegmentNo.value = nextPositionSegmentNo;
    contextChapterProgressLabel.value = nextChapterProgressLabel;
    contextDocumentProgressLabel.value = nextDocumentProgressLabel;
    viewerFontFamily.value = nextViewerFontFamily;
    audioRevision.value = nextAudioRevision;
    queuePlaybackPositionRestore();
  }

  function setExternalItems(nextItems: SegmentAudioPlayerItem[]) {
    externalItems.value = nextItems as PlaybackItem[];
    queuePlaybackPositionRestore();
  }

  async function reloadPlaybackMediaItems() {
    await timelinePlayer.reloadMediaItems();
  }

  function canPlaySegment(segmentNo: number) {
    return timelinePlayer.canPlaySegment(segmentNo);
  }

  function cancelPendingPlaybackPositionRestore() {
    playbackIntentGeneration += 1;
    const normalizedBookId = String(bookId.value || "").trim();
    pendingPlaybackPositionRestore = null;
    blockedRestoreBooks.delete(normalizedBookId);
    playbackRestoreError.value = "";
    if (normalizedBookId) {
      restoredPlaybackPositionBookIds.add(normalizedBookId);
    }
  }

  async function playSegmentFromStart(segmentNo: number) {
    const normalizedSegmentNo = normalizeViewerSegmentNo(segmentNo);
    if (normalizedSegmentNo === null) return;
    cancelPendingPlaybackPositionRestore();
    const generation = playbackIntentGeneration;
    selectedSegmentNo.value = normalizedSegmentNo;
    await reloadPlaybackMediaItems();
    if (generation !== playbackIntentGeneration) return;
    await timelinePlayer.seekToSegment(normalizedSegmentNo, { preferLatestArtifact: true });
    if (generation !== playbackIntentGeneration) return;
    if (!timelinePlayer.isPlaying.value) {
      await timelinePlayer.play();
    }
  }

  async function loadBookPlayerSettings(nextBookId: string) {
    if (!nextBookId) return;
    await loadPlayerSettings();
    await loadListeningState(nextBookId);
    if (bookId.value !== nextBookId) return;
    const settings = getListeningRecord<AppConfigPlayerSettings>(nextBookId, "settings/player");
    applyingPlayerSettings = true;
    applyPlayerSettings(settings ? normalizePlayerSettings(settings) : playerDefaults);
    await nextTick();
    applyingPlayerSettings = false;
  }

  function loadPlayerSettings() {
    if (loadingPlayerDefaults) return loadingPlayerDefaults;
    loadingPlayerDefaults = (async () => {
      try {
        const config = await getAppConfig();
        playerDefaults = normalizePlayerSettings(config.player);
        if (!bookId.value) {
          applyingPlayerSettings = true;
          applyPlayerSettings(playerDefaults);
          await nextTick();
          applyingPlayerSettings = false;
        }
      } catch (error) { playbackRestoreError.value = String(error); }
    })();
    return loadingPlayerDefaults;
  }

  function persistPlaybackPositionNow() {
    const normalizedBookId = String(bookId.value || "").trim();
    const segmentNo = currentSegmentNo.value ?? selectedSegmentNo.value;
    const item = currentItem.value ?? selectedSegment.value;
    const segmentUid = currentSegmentUid.value ?? (String(item?.segment_uid || "").trim() || null);
    if (!playbackPositionMoved || !normalizedBookId || segmentNo === null || !segmentUid || pendingPlaybackPositionRestore
      || !restoredPlaybackPositionBookIds.has(normalizedBookId) || blockedRestoreBooks.has(normalizedBookId)) return;
    playbackPositionMoved = false;
    void writeStoredPlaybackPosition(normalizedBookId, {
      segment_uid: segmentUid,
      offset_ms: Math.round(segmentRelativeTimeSec.value * 1000),
    });
  }

  function schedulePlaybackPositionPersist() {
    if (timelinePlayer.isPlaying.value) playbackPositionMoved = true;
    if (playbackPositionPersistTimer) return;
    playbackPositionPersistTimer = window.setTimeout(() => {
      playbackPositionPersistTimer = null;
      persistPlaybackPositionNow();
    }, 1000);
  }

  function resolveStoredPlaybackSegmentNo(stored: StoredPlaybackPosition) {
    const itemByUid = items.value.find((item) => item.segment_uid === stored.segment_uid);
    return getSegmentNo(itemByUid);
  }

  async function queuePlaybackPositionRestore(resume = false) {
    const normalizedBookId = String(bookId.value || "").trim();
    if (!normalizedBookId || restoredPlaybackPositionBookIds.has(normalizedBookId)) return;
    const generation = playbackIntentGeneration;
    const stored = await getStoredPlaybackPosition(normalizedBookId);
    if (generation !== playbackIntentGeneration || restoredPlaybackPositionBookIds.has(normalizedBookId)) return;
    if (!stored) { restoredPlaybackPositionBookIds.add(normalizedBookId); return; }
    if (items.value.length === 0) return;
    const restoredSegmentNo = resolveStoredPlaybackSegmentNo(stored);
    if (restoredSegmentNo === null) {
      blockedRestoreBooks.add(normalizedBookId);
      playbackRestoreError.value = t("playback.savedSentenceMissingInThisVersion");
      console.warn("[playback-position-contract] stored segment_uid unresolved", {
        bookId: normalizedBookId,
        segmentUid: stored.segment_uid,
      });
      restoredPlaybackPositionBookIds.add(normalizedBookId);
      return;
    }
    pendingPlaybackPositionRestore = { bookId: normalizedBookId, position: stored, resume, seeking: false };
    selectedSegmentNo.value = restoredSegmentNo;
    await applyPendingPlaybackPositionRestore();
  }

  async function applyPendingPlaybackPositionRestore() {
    const pending = pendingPlaybackPositionRestore;
    if (!pending || pending.bookId !== bookId.value) return;
    if (restoredPlaybackPositionBookIds.has(pending.bookId)) {
      pendingPlaybackPositionRestore = null;
      return;
    }
    await nextTick();
    if (
      pendingPlaybackPositionRestore !== pending
      || pending.seeking
      || restoredPlaybackPositionBookIds.has(pending.bookId)
    ) {
      return;
    }
    const restoredSegmentNo = resolveStoredPlaybackSegmentNo(pending.position);
    if (restoredSegmentNo === null) return;
    const selectedNo = getSegmentNo(selectedSegment.value);
    if (selectedNo !== restoredSegmentNo || !timelinePlayer.activeMedia.value || segmentDurationSec.value <= 0) {
      return;
    }
    const generation = playbackIntentGeneration;
    if (!timelinePlayer.canPlaySegment(restoredSegmentNo)) {
      blockedRestoreBooks.add(pending.bookId);
      playbackRestoreError.value = t("playback.savedSentenceHasNoAudioHistory");
      pendingPlaybackPositionRestore = null;
      return;
    }
    const relativeTimeSec = Math.min(Math.max(0, pending.position.offset_ms / 1000), Math.max(0, segmentDurationSec.value - 0.01));
    // Loading the source also triggers the activeMedia watcher.
    pending.seeking = true;
    await timelinePlayer.seekToOffset(segmentStartSec.value + relativeTimeSec);
    if (pendingPlaybackPositionRestore !== pending) return;
    blockedRestoreBooks.delete(pending.bookId);
    playbackRestoreError.value = "";
    restoredPlaybackPositionBookIds.add(pending.bookId);
    pendingPlaybackPositionRestore = null;
    if (pending.resume && generation === playbackIntentGeneration && !timelinePlayer.audioLoadError.value) {
      await timelinePlayer.play();
    }
  }

  function applyPlayerSettings(settings: AppConfigPlayerSettings) {
    continuousMode.value = settings.mode === "continuous";
    timelinePlayer.playbackRate.value = settings.playbackRate;
    timelinePlayer.volume.value = settings.volume;
    effectivePlaybackMode.value = settings.playbackMode;
    timeDisplayMode.value = settings.timeDisplayMode;
  }

  function currentPlayerSettings(): AppConfigPlayerSettings {
    return {
      mode: continuousMode.value ? "continuous" : "segment",
      playbackRate: effectivePlaybackRate.value,
      volume: effectiveVolume.value,
      playbackMode: effectivePlaybackMode.value,
      timeDisplayMode: timeDisplayMode.value,
    };
  }

  async function handlePlayToggle() {
    if (timelinePlayer.isPlaying.value) {
      playbackIntentGeneration += 1;
      timelinePlayer.pause();
      return;
    }
    if (!canPlay.value) return;
    cancelPendingPlaybackPositionRestore();
    await timelinePlayer.play();
  }

  function seekBySeconds(deltaSeconds: number) {
    playbackIntentGeneration += 1;
    playbackPositionMoved = true;
    if (!continuousMode.value && segmentDurationSec.value > 0) {
      void timelinePlayer.seekToOffset(segmentStartSec.value + segmentRelativeTimeSec.value + deltaSeconds);
      return;
    }
    void timelinePlayer.seekBySeconds(deltaSeconds);
  }

  function seekByRatio(ratio: number) {
    playbackIntentGeneration += 1;
    playbackPositionMoved = true;
    if (!continuousMode.value && segmentDurationSec.value > 0) {
      void timelinePlayer.seekToOffset(segmentStartSec.value + Math.max(0, Math.min(1, ratio)) * segmentDurationSec.value);
      return;
    }
    void timelinePlayer.seekByRatio(ratio);
  }

  function selectPrevious() {
    playbackPositionMoved = true;
    selectPlaybackSegment(getSegmentNo(previousPlayableItem.value));
  }

  function selectNext() {
    playbackPositionMoved = true;
    selectPlaybackSegment(getSegmentNo(nextPlayableItem.value));
  }

  function togglePlayerMode() {
    continuousMode.value = !continuousMode.value;
  }

  function cyclePlaybackMode() {
    const modes: PlaybackAdvanceMode[] = ["single", "continue", "repeat"];
    const currentIndex = modes.indexOf(effectivePlaybackMode.value);
    effectivePlaybackMode.value = modes[(currentIndex + 1) % modes.length] ?? "single";
  }

  function adjustPlaybackRate(delta: number) {
    effectivePlaybackRate.value = Math.round((effectivePlaybackRate.value + delta) * 10) / 10;
  }

  function handleCompactCommand(payload: CompactPlaybackCommandPayload) {
    const command = typeof payload === "string" ? payload : payload.command;
    if (command === "toggle") {
      void handlePlayToggle();
      return;
    }
    if (command === "previous") {
      selectPrevious();
      return;
    }
    if (command === "next") {
      selectNext();
      return;
    }
    if (command === "select-previous-text") {
      selectTextNeighbor("previous");
      return;
    }
    if (command === "select-next-text") {
      selectTextNeighbor("next");
      return;
    }
    if (command === "seek-back") {
      seekBySeconds(-10);
      return;
    }
    if (command === "seek-forward") {
      seekBySeconds(10);
      return;
    }
    if (command === "sleep") {
      if (typeof payload === "object" && payload.choice) setSleepTimer(payload.choice);
      return;
    }
    if (command === "seek-ratio") {
      const ratio = typeof payload === "object" ? Number(payload.ratio) : Number.NaN;
      if (Number.isFinite(ratio)) {
        seekByRatio(ratio);
      }
      return;
    }
    if (command === "toggle-mode") {
      togglePlayerMode();
      return;
    }
    if (command === "toggle-bookmark") {
      const segmentNo = currentSegmentNo.value;
      if (segmentNo !== null && currentSegmentUid.value && toggleBookmarkHandler) {
        void toggleBookmarkHandler(segmentNo);
      }
      return;
    }
    if (command === "rate") {
      const value = typeof payload === "object" ? Number(payload.value) : Number.NaN;
      if (Number.isFinite(value)) {
        effectivePlaybackRate.value = value;
      }
      return;
    }
    if (command === "volume") {
      const value = typeof payload === "object" ? Number(payload.value) : Number.NaN;
      if (Number.isFinite(value)) {
        effectiveVolume.value = value;
      }
    }
  }

  /** `m:ss`, or `h:mm:ss` from an hour, like Readio. */
  function formatClock(totalSeconds: number) {
    const safeSeconds = Math.max(0, Math.floor(totalSeconds));
    const hours = Math.floor(safeSeconds / 3600);
    const minutes = Math.floor(safeSeconds / 60) % 60;
    const seconds = String(safeSeconds % 60).padStart(2, "0");
    return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}` : `${minutes}:${seconds}`;
  }
  watch(
    [
      continuousMode,
      effectivePlaybackRate,
      effectiveVolume,
      effectivePlaybackMode,
      timeDisplayMode,
    ],
    () => {
      if (applyingPlayerSettings) return;
      const value = currentPlayerSettings();
      if (bookId.value) void saveListeningRecord(bookId.value, "settings/player", value);
      else void patchAppConfig({ player: value });
    },
  );

  watch(
    [
      bookId,
      currentSegmentNo,
      selectedSegmentNo,
      effectiveCurrentTimeSec,
      effectiveDurationSec,
    ],
    schedulePlaybackPositionPersist,
  );

  watch(
    [
      () => timelinePlayer.activeMedia.value,
      selectedSegment,
      segmentDurationSec,
    ],
    () => {
      void applyPendingPlaybackPositionRestore();
    },
  );

  async function resolvePositionConflict(conflict: PositionConflict, keep: "current" | "cloud") {
    if (conflict.kind !== "playback" || sharedBookId(bookId.value) !== conflict.book_id) {
      return choosePosition(conflict, keep);
    }
    const generation = ++playbackIntentGeneration;
    const playing = effectiveIsPlaying.value;
    if (playing) {
      pausingForChoice = true;
      timelinePlayer.pause();
      playbackPositionMoved = true;
      await nextTick();
      pausingForChoice = false;
    }
    persistPlaybackPositionNow();
    await choosePosition(conflict, keep);
    if (generation !== playbackIntentGeneration) return;
    if (keep === "current") {
      if (playing) await timelinePlayer.play();
      return;
    }
    // Drop the old chapter before resolving the chosen UID and its relative offset.
    timelinePlayer.clearPlayer();
    playbackPositionMoved = false;
    pendingPlaybackPositionRestore = null;
    blockedRestoreBooks.delete(bookId.value);
    playbackRestoreError.value = "";
    restoredPlaybackPositionBookIds.delete(bookId.value);
    await queuePlaybackPositionRestore(playing);
  }

  watch(effectiveIsPlaying, (playing) => {
    if (!playing && !pausingForChoice) {
      playbackPositionMoved = true;
      persistPlaybackPositionNow();
      void syncListeningState();
    }
  });
  window.addEventListener("beforeunload", persistPlaybackPositionNow);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) persistPlaybackPositionNow();
  });

  watch(compactSnapshot, publishCompactPlaybackSnapshot, { deep: true });
  initializeCompactPlaybackBridge({
    getSnapshot: () => compactSnapshot.value,
    onCommand: handleCompactCommand,
  });

  return {
    activeMedia: timelinePlayer.activeMedia,
    bookId,
    canPlay,
    canPlaySegment,
    compactSnapshot,
    continuousMode,
    currentChapterTitle,
    currentItem,
    currentSpeakerLabel,
    effectiveAudioLoadError,
    playbackRestoreError,
    sleepChoice,
    sleepRemainingSec,
    setSleepTimer,
    chapterElapsedLabel: computed(() => formatClock(timelinePlayer.currentTimeSec.value)),
    chapterDurationLabel: computed(() => formatClock(timelinePlayer.durationSec.value)),
    chapterRemainingLabel: computed(() => formatClock((timelinePlayer.durationSec.value - timelinePlayer.currentTimeSec.value) / effectivePlaybackRate.value)),
    bookRemainingLabel,
    effectiveCurrentTimeSec,
    effectiveDurationSec,
    effectiveIsLoading,
    effectiveIsPlaying,
    effectivePlaybackMode,
    effectivePlaybackRate,
    effectiveProgressRatio,
    effectiveTimeLabel,
    effectiveVolume,
    handlePlayToggle,
    items,
    loadPlayerSettings,
    nextItem,
    nextSegment: nextPlayableItem,
    playbackTopLine,
    playSegmentFromStart,
    previousItem,
    previousSegment: previousPlayableItem,
    reloadPlaybackMediaItems,
    resolvePositionConflict,
    seekByRatio,
    seekBySeconds,
    selectedSegment,
    selectedSegmentNo,
    currentSegmentNo,
    segmentRelativeTimeSec,
    setContext,
    setExternalItems,
    setHandlers,
    setBookmarkContext,
    selectNext,
    selectPrevious,
    adjustPlaybackRate,
    cyclePlaybackMode,
    handleCompactCommand,
    timeDisplayMode,
    togglePlayerMode,
  };
});
