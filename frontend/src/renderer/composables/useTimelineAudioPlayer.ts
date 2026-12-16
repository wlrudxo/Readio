import { t } from "../i18n";
import { computed, onBeforeUnmount, ref, shallowRef, watch, type Ref } from "vue";
import { apiUrl, getAudioPlayback, type AudioPlaybackManifest } from "../lib/api";
import { normalizeViewerSegmentNo } from "../lib/readerLocation";
import type { PlaybackAdvanceMode, SegmentAudioPlayerItem } from "../types/playback";

export type TimelinePlaybackItem = Partial<SegmentAudioPlayerItem> & {
  segment_uid: string;
  segment_no: number;
  skip_tts?: boolean;
  start_ms: number;
  end_ms: number;
  duration_ms: number;
};

export type TimelinePlaybackMedia = {
  media_index: number;
  media_uid: string;
  start_segment_no: number;
  end_segment_no: number;
  chapter_uid?: string | null;
  chapter_index?: number | null;
  chapter_title?: string | null;
  chapter_href?: string | null;
  duration_ms: number;
  chapter_start_ms: number;
  chapter_end_ms: number;
  spoken_count: number;
  skip_count: number;
  audio_url: string;
  lead_in_ms: number;
  revision: string;
  items: TimelinePlaybackItem[];
};

type UseTimelineAudioPlayerOptions = {
  audioRevision: Ref<number>;
  stopAfterChapterUid: Ref<string | null>;
  onChapterSleepEnd: () => void;
  bookId: Ref<string>;
  playbackScope?: Ref<"segment" | "continuous">;
  selectedSegment: Ref<SegmentAudioPlayerItem | null>;
  ttsSettings: Ref<{
    sameSpeakerPauseMs: number;
    paragraphBreakPauseMs: number;
    speakerChangePauseMs: number;
  }>;
  onSelectSegment: (segmentNo: number | null) => void;
  onPlayingSegmentChange?: (segmentNo: number | null) => void;
};

type MetadataWaiter = {
  generation: number;
  resolve: () => void;
  reject: (error: Error) => void;
};

type SeekWaiter = MetadataWaiter & {
  targetSec: number;
};

function getSegmentNo(item: { segment_no?: number | null } | null | undefined) {
  return normalizeViewerSegmentNo(item?.segment_no);
}

function mediaIdentity(media: TimelinePlaybackMedia) {
  return media.media_uid;
}

function sameArtifact(left: TimelinePlaybackMedia | null, right: TimelinePlaybackMedia | null) {
  return Boolean(left && right && mediaIdentity(left) === mediaIdentity(right) && left.revision === right.revision);
}

function normalizedUrl(value: string) {
  try {
    return new URL(value).href;
  } catch {
    return value;
  }
}

export function useTimelineAudioPlayer(options: UseTimelineAudioPlayerOptions) {
  // `audio` is the active playback element and `preloadAudio` buffers the
  // following media. transitionToNextMedia() swaps their roles for a gapless
  // handoff, so both are reassignable.
  let audio = new Audio();
  let preloadAudio = new Audio();
  audio.preload = "metadata";
  audio.preservesPitch = true;
  preloadAudio.preload = "auto";
  preloadAudio.preservesPitch = true;
  preloadAudio.muted = true;

  const mediaItems = ref<TimelinePlaybackMedia[]>([]);
  const activeSnapshot = shallowRef<TimelinePlaybackMedia | null>(null);
  const loadingMediaItems = ref(false);
  const mediaItemsError = ref("");
  const audioLoadError = ref("");
  const isPlaying = ref(false);
  const isLoading = ref(false);
  const playbackMode = ref<PlaybackAdvanceMode>("continue");
  const playbackRate = ref(1);
  const volume = ref(1);
  const currentTimeSec = ref(0);
  const currentMediaIndex = ref<number | null>(null);
  const currentItemSegmentNo = ref<number | null>(null);

  let rafId = 0;
  let sourceGeneration = 0;
  let manifestLoadGeneration = 0;
  let expectedSourceUrl = "";
  let metadataWaiter: MetadataWaiter | null = null;
  let seekWaiter: SeekWaiter | null = null;
  let scopedSegmentUid = "";
  let boundaryActionPending = false;
  let preloadedMediaIdentity = "";
  let gapDeadline = 0;
  let pausedGap: { mediaUid: string; durationMs: number } | null = null;
  let gapTimer: ReturnType<typeof setTimeout> | null = null;
  let finishGap: ((continuePlaying: boolean) => void) | null = null;

  function cancelGap() {
    pausedGap = null;
    if (gapTimer !== null) clearTimeout(gapTimer);
    gapTimer = null;
    finishGap?.(false);
    finishGap = null;
  }

  async function waitForGap(durationMs: number) {
    if (durationMs <= 0) return true;
    isPlaying.value = true;
    gapDeadline = performance.now() + durationMs / playbackRate.value;
    return new Promise<boolean>((resolve) => {
      finishGap = resolve;
      gapTimer = setTimeout(() => {
        gapTimer = null;
        finishGap = null;
        resolve(true);
      }, durationMs / playbackRate.value);
    });
  }

  function playbackScope() {
    return options.playbackScope?.value === "segment" ? "segment" : "continuous";
  }

  function debugPlayback(event: string, detail: Record<string, unknown> = {}) {
    if (typeof localStorage === "undefined" || localStorage.getItem("playbackDebug") !== "1") return;
    console.debug("[audio-playback]", { event, at: performance.now(), ...detail });
  }

  function emitPlayingSegment(segmentNo: number | null) {
    if (currentItemSegmentNo.value === segmentNo) return;
    currentItemSegmentNo.value = segmentNo;
    options.onPlayingSegmentChange?.(segmentNo);
  }

  function toTimelineMediaItems(manifest: AudioPlaybackManifest): TimelinePlaybackMedia[] {
    return manifest.media.map((media, index) => ({
      media_index: index + 1,
      media_uid: media.media_uid,
      start_segment_no: media.items[0].segment_no,
      end_segment_no: media.items[media.items.length - 1].segment_no,
      chapter_uid: media.chapter_uid,
      chapter_index: media.chapter_index,
      chapter_title: media.chapter_title,
      duration_ms: media.duration_ms,
      lead_in_ms: media.lead_in_ms,
      chapter_start_ms: media.chapter_start_ms,
      chapter_end_ms: media.chapter_start_ms + media.duration_ms,
      spoken_count: media.items.filter(item => !item.skip_tts).length,
      skip_count: media.items.filter(item => item.skip_tts).length,
      audio_url: apiUrl(media.audio_url),
      revision: media.revision,
      items: media.items.map(item => ({
        ...item,
        start_ms: media.chapter_start_ms + item.start_ms,
        end_ms: media.chapter_start_ms + item.end_ms,
      })),
    }));
  }

  function findMediaForSegment(segmentNo: number | null, source = mediaItems.value) {
    if (segmentNo === null) return null;
    return source.find((media) => media.items.some((item) => getSegmentNo(item) === segmentNo)) ?? null;
  }

  function findItemBySegmentNo(media: TimelinePlaybackMedia | null, segmentNo: number | null) {
    if (!media || segmentNo === null) return null;
    return media.items.find((item) => getSegmentNo(item) === segmentNo) ?? null;
  }

  function findItemByUid(media: TimelinePlaybackMedia | null, segmentUid: string) {
    if (!media || !segmentUid) return null;
    return media.items.find((item) => item.segment_uid === segmentUid) ?? null;
  }

  function canPlaySegment(segmentNo: number) {
    const media = findMediaForSegment(segmentNo);
    const item = findItemBySegmentNo(media, segmentNo);
    return Boolean(
      media?.audio_url
      && item
      && !item.skip_tts
      && item.end_ms > item.start_ms,
    );
  }

  function latestEquivalentMedia(snapshot: TimelinePlaybackMedia | null) {
    if (!snapshot) return null;
    const currentItem = findItemBySegmentNo(snapshot, currentItemSegmentNo.value);
    if (currentItem?.segment_uid) {
      const byUid = mediaItems.value.find((media) => media.items.some((item) => item.segment_uid === currentItem.segment_uid));
      return byUid ?? null;
    }
    return mediaItems.value.find((media) => mediaIdentity(media) === mediaIdentity(snapshot)) ?? null;
  }

  const selectedMediaIndex = computed(() => {
    const selectedSegmentNo = getSegmentNo(options.selectedSegment.value);
    if (selectedSegmentNo === null) return -1;
    return mediaItems.value.findIndex((media) => media.items.some((item) => getSegmentNo(item) === selectedSegmentNo));
  });

  const activeMedia = computed(() => {
    if (activeSnapshot.value) return activeSnapshot.value;
    if (selectedMediaIndex.value >= 0) return mediaItems.value[selectedMediaIndex.value] ?? null;
    if (currentMediaIndex.value !== null) return mediaItems.value[currentMediaIndex.value] ?? null;
    return mediaItems.value[0] ?? null;
  });

  function chapterMediaItemsFor(media: TimelinePlaybackMedia | null) {
    if (!media) return [];
    return mediaItems.value.filter((candidate) => candidate.chapter_uid === media.chapter_uid);
  }

  function mediaStartSec(media: TimelinePlaybackMedia | null) {
    return Math.max(0, Number(media?.chapter_start_ms || 0) / 1000);
  }

  function mediaEndSec(media: TimelinePlaybackMedia | null) {
    return Math.max(mediaStartSec(media), Number(media?.chapter_end_ms || 0) / 1000);
  }

  function itemLocalStartSec(media: TimelinePlaybackMedia, item: TimelinePlaybackItem) {
    return Math.max(0, (Number(item.start_ms) - Number(media.chapter_start_ms)) / 1000);
  }

  function itemLocalEndSec(media: TimelinePlaybackMedia, item: TimelinePlaybackItem) {
    return Math.max(itemLocalStartSec(media, item), (Number(item.end_ms) - Number(media.chapter_start_ms)) / 1000);
  }

  const durationSec = computed(() => {
    const chapterMediaItems = chapterMediaItemsFor(activeMedia.value);
    return chapterMediaItems.length ? Math.max(...chapterMediaItems.map((media) => mediaEndSec(media))) : 0;
  });
  const nextMedia = computed(() => {
    const snapshot = activeMedia.value;
    if (!snapshot) return null;
    const index = mediaItems.value.findIndex((media) => mediaIdentity(media) === mediaIdentity(snapshot));
    return index >= 0 ? mediaItems.value[index + 1] ?? null : null;
  });

  function clearPreloadedMedia() {
    preloadedMediaIdentity = "";
    preloadAudio.pause();
    preloadAudio.removeAttribute("src");
    preloadAudio.load();
  }

  function preloadFollowingMedia(media: TimelinePlaybackMedia | null) {
    if (!media) {
      clearPreloadedMedia();
      return;
    }
    const index = mediaItems.value.findIndex((candidate) => mediaIdentity(candidate) === mediaIdentity(media));
    const following = index >= 0 ? mediaItems.value[index + 1] ?? null : null;
    if (
      !following?.audio_url
    ) {
      clearPreloadedMedia();
      return;
    }
    const identity = `${mediaIdentity(following)}:${following.revision}`;
    if (preloadedMediaIdentity === identity) return;
    preloadedMediaIdentity = identity;
    preloadAudio.src = following.audio_url;
    preloadAudio.load();
    debugPlayback("preload", { identity, src: preloadAudio.src });
  }

  function sourceMatches() {
    if (!expectedSourceUrl) return false;
    return normalizedUrl(audio.currentSrc || audio.src) === normalizedUrl(expectedSourceUrl);
  }

  function rejectMetadataWaiter(message: string) {
    const waiter = metadataWaiter;
    metadataWaiter = null;
    waiter?.reject(new Error(message));
  }

  function rejectSeekWaiter(message: string) {
    const waiter = seekWaiter;
    seekWaiter = null;
    waiter?.reject(new Error(message));
  }

  function stopProgressLoop() {
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  function itemForTime(media: TimelinePlaybackMedia, timeSec: number) {
    const timeMs = Math.max(0, timeSec * 1000);
    const contained = media.items.find((item) => Number(item.start_ms) <= timeMs && timeMs < Number(item.end_ms));
    if (contained) return contained;
    for (let index = media.items.length - 1; index >= 0; index -= 1) {
      const item = media.items[index];
      if (Number(item.end_ms) <= timeMs && !item.skip_tts) return item;
    }
    const selectedNo = getSegmentNo(options.selectedSegment.value);
    return findItemBySegmentNo(media, selectedNo) ?? media.items.find((item) => !item.skip_tts) ?? media.items[0] ?? null;
  }

  function updateCurrentItemFromTime() {
    const snapshot = activeSnapshot.value;
    if (!snapshot) return;
    const item = itemForTime(snapshot, mediaStartSec(snapshot) + Math.max(0, Number(audio.currentTime) || 0));
    emitPlayingSegment(getSegmentNo(item));
  }

  function scopedItem() {
    const snapshot = activeSnapshot.value;
    return findItemByUid(snapshot, scopedSegmentUid)
      ?? findItemBySegmentNo(snapshot, currentItemSegmentNo.value)
      ?? null;
  }

  async function playCurrentSource(generation = sourceGeneration) {
    if (generation !== sourceGeneration || !sourceMatches()) return;
    try {
      await audio.play();
      if (generation !== sourceGeneration) return;
    } catch (error) {
      if (generation !== sourceGeneration) return;
      audioLoadError.value = error instanceof Error ? error.message : t("timelineAudioPlayer.couldNotPlayAudio");
      isPlaying.value = false;
    }
  }

  function startProgressLoop() {
    stopProgressLoop();
    const tick = () => {
      if (!isPlaying.value || !activeSnapshot.value) {
        rafId = 0;
        return;
      }
      const snapshot = activeSnapshot.value;
      currentTimeSec.value = mediaStartSec(snapshot) + Math.max(0, Number(audio.currentTime) || 0);
      updateCurrentItemFromTime();
      const target = scopedItem();
      if (
        playbackScope() === "segment"
        && target
        && playbackMode.value !== "continue"
        && currentTimeSec.value * 1000 >= Number(target.end_ms) - 10
        && !boundaryActionPending
      ) {
        boundaryActionPending = true;
        if (playbackMode.value === "repeat") {
          audio.currentTime = itemLocalStartSec(snapshot, target);
          currentTimeSec.value = mediaStartSec(snapshot) + audio.currentTime;
          boundaryActionPending = false;
        } else {
          audio.pause();
          audio.currentTime = itemLocalEndSec(snapshot, target);
          currentTimeSec.value = mediaStartSec(snapshot) + audio.currentTime;
          isPlaying.value = false;
          boundaryActionPending = false;
          return;
        }
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
  }

  function normalizedAudioTime(offsetSec: number) {
    const mediaDurationSec = Math.max(0, Number(activeSnapshot.value?.duration_ms || 0) / 1000);
    const upper = Math.max(0, Math.min(
      mediaDurationSec,
      Number.isFinite(audio.duration) ? audio.duration : mediaDurationSec,
    ));
    return Math.max(0, Math.min(upper, Number(offsetSec) || 0));
  }

  async function seekAudioTime(offsetSec: number, generation = sourceGeneration) {
    if (generation !== sourceGeneration) return false;
    const normalized = normalizedAudioTime(offsetSec);
    if (Math.abs(audio.currentTime - normalized) < 0.001 && !audio.seeking) {
      currentTimeSec.value = mediaStartSec(activeSnapshot.value) + normalized;
      updateCurrentItemFromTime();
      return true;
    }

    rejectSeekWaiter(t("timelineAudioPlayer.newSeekStarted"));
    try {
      await new Promise<void>((resolve, reject) => {
        seekWaiter = { generation, targetSec: normalized, resolve, reject };
        audio.currentTime = normalized;
        currentTimeSec.value = mediaStartSec(activeSnapshot.value) + normalized;
        if (!audio.seeking) {
          seekWaiter = null;
          updateCurrentItemFromTime();
          resolve();
        }
      });
    } catch {
      return false;
    }
    if (generation !== sourceGeneration || !sourceMatches()) return false;
    currentTimeSec.value = mediaStartSec(activeSnapshot.value) + Math.max(0, Number(audio.currentTime) || 0);
    updateCurrentItemFromTime();
    return true;
  }

  function clampRelativeOffsetSec(item: TimelinePlaybackItem, relativeOffsetSec: number) {
    const durationSec = Math.max(0, (Number(item.end_ms) - Number(item.start_ms)) / 1000);
    return Math.max(0, Math.min(Number(relativeOffsetSec) || 0, Math.max(0, durationSec - 0.01)));
  }

  async function setSource(
    media: TimelinePlaybackMedia,
    sourceOptions: {
      absoluteOffsetSec?: number;
      segmentNo?: number | null;
      segmentUid?: string;
      relativeOffsetSec?: number;
      resume?: boolean;
    } = {},
  ) {
    cancelGap();
    if (!media.audio_url) {
      audioLoadError.value = t("timelineAudioPlayer.audioPathMissing");
      return false;
    }
    const generation = sourceGeneration + 1;
    sourceGeneration = generation;
    rejectMetadataWaiter(t("timelineAudioPlayer.audioSourceChanged"));
    rejectSeekWaiter(t("timelineAudioPlayer.audioSourceChanged"));
    audio.pause();
    stopProgressLoop();
    isPlaying.value = false;
    isLoading.value = true;
    audioLoadError.value = "";
    activeSnapshot.value = media;
    currentMediaIndex.value = mediaItems.value.findIndex((item) => mediaIdentity(item) === mediaIdentity(media));
    expectedSourceUrl = media.audio_url;
    audio.src = expectedSourceUrl;
    audio.load();
    debugPlayback("src", { generation, revision: media.revision, src: expectedSourceUrl });

    try {
      await new Promise<void>((resolve, reject) => {
        metadataWaiter = { generation, resolve, reject };
        if (audio.readyState >= 1 && sourceMatches()) {
          metadataWaiter = null;
          resolve();
        }
      });
    } catch (error) {
      if (generation !== sourceGeneration) return false;
      audioLoadError.value = error instanceof Error ? error.message : t("timelineAudioPlayer.couldNotLoadAudioMetadata");
      isLoading.value = false;
      return false;
    }
    if (generation !== sourceGeneration) return false;

    const targetItem = sourceOptions.segmentUid
      ? findItemByUid(media, sourceOptions.segmentUid)
      : findItemBySegmentNo(media, sourceOptions.segmentNo ?? null);
    const offsetSec = sourceOptions.absoluteOffsetSec ?? (
      targetItem
        ? itemLocalStartSec(media, targetItem)
          + clampRelativeOffsetSec(targetItem, Number(sourceOptions.relativeOffsetSec) || 0)
        : 0
    );
    if (!await seekAudioTime(offsetSec, generation)) {
      if (generation === sourceGeneration) isLoading.value = false;
      return false;
    }
    if (targetItem) {
      scopedSegmentUid = targetItem.segment_uid;
      emitPlayingSegment(getSegmentNo(targetItem));
    }
    isLoading.value = false;
    preloadFollowingMedia(media);
    if (sourceOptions.resume) await playCurrentSource(generation);
    return true;
  }

  function activatePreloadedMedia(media: TimelinePlaybackMedia, startItem: TimelinePlaybackItem | null) {
    if (!media.audio_url) return false;
    const identity = `${mediaIdentity(media)}:${media.revision}`;
    if (preloadedMediaIdentity !== identity) return false;
    const targetUrl = media.audio_url;
    if (normalizedUrl(preloadAudio.currentSrc || preloadAudio.src) !== normalizedUrl(targetUrl)) return false;
    if (preloadAudio.error || preloadAudio.readyState < 1) return false;

    const generation = sourceGeneration + 1;
    sourceGeneration = generation;
    rejectMetadataWaiter(t("timelineAudioPlayer.audioSourceChanged"));
    rejectSeekWaiter(t("timelineAudioPlayer.audioSourceChanged"));
    stopProgressLoop();

    const previous = audio;
    const next = preloadAudio;
    detachAudioListeners(previous);
    previous.pause();

    // Promote the preloaded element to the active role.
    next.muted = previous.muted;
    next.volume = previous.volume;
    next.playbackRate = previous.playbackRate;
    next.preload = "metadata";
    attachAudioListeners(next);
    audio = next;

    // Demote the old element to the preload role.
    previous.removeAttribute("src");
    previous.load();
    previous.muted = true;
    previous.preload = "auto";
    preloadAudio = previous;
    preloadedMediaIdentity = "";

    audioLoadError.value = "";
    isLoading.value = false;
    activeSnapshot.value = media;
    currentMediaIndex.value = mediaItems.value.findIndex((item) => mediaIdentity(item) === mediaIdentity(media));
    expectedSourceUrl = targetUrl;

    const startOffsetSec = startItem ? itemLocalStartSec(media, startItem) : 0;
    if (Math.abs((Number(audio.currentTime) || 0) - startOffsetSec) > 0.01) {
      audio.currentTime = startOffsetSec;
    }
    currentTimeSec.value = mediaStartSec(media) + startOffsetSec;
    if (startItem) {
      scopedSegmentUid = startItem.segment_uid;
      emitPlayingSegment(getSegmentNo(startItem));
    }
    debugPlayback("swap", { generation, revision: media.revision, src: targetUrl });
    return true;
  }

  async function transitionToNextMedia(gapDurationMs?: number) {
    const following = nextMedia.value;
    if (!following) {
      isPlaying.value = false;
      currentTimeSec.value = mediaEndSec(activeSnapshot.value);
      return;
    }
    if (!await waitForGap(gapDurationMs ?? following.lead_in_ms)) return;
    const startItem = following.items.find((item) => !item.skip_tts) ?? following.items[0] ?? null;
    const startSegmentNo = getSegmentNo(startItem);
    if (startSegmentNo !== null) options.onSelectSegment(startSegmentNo);
    if (activatePreloadedMedia(following, startItem)) {
      await playCurrentSource();
      preloadFollowingMedia(following);
      return;
    }
    await setSource(following, { segmentNo: startSegmentNo, resume: true });
  }

  async function handleEnded() {
    stopProgressLoop();
    isPlaying.value = false;
    currentTimeSec.value = mediaEndSec(activeSnapshot.value);
    const following = nextMedia.value;
    const hasFollowingMediaInChapter = Boolean(
      following
      && activeSnapshot.value
      && following.chapter_uid === activeSnapshot.value.chapter_uid,
    );
    if (!hasFollowingMediaInChapter && options.stopAfterChapterUid.value === activeSnapshot.value?.chapter_uid) {
      options.onChapterSleepEnd();
      return;
    }
    const target = scopedItem();
    if (playbackScope() === "segment") {
      if (playbackMode.value === "repeat" && target) {
        const snapshot = activeSnapshot.value;
        if (!snapshot || !await seekAudioTime(itemLocalStartSec(snapshot, target))) return;
        await playCurrentSource();
        return;
      }
      if (playbackMode.value === "continue") await transitionToNextMedia();
      return;
    }
    if (hasFollowingMediaInChapter) {
      await transitionToNextMedia();
      return;
    }
    if (playbackMode.value === "repeat") {
      await seekToOffset(0);
      if (!activeSnapshot.value || !expectedSourceUrl) return;
      await playCurrentSource();
      return;
    }
    if (playbackMode.value === "continue") await transitionToNextMedia();
  }

  function handleLoadedMetadata() {
    if (!sourceMatches()) return;
    debugPlayback("loadedmetadata", { generation: sourceGeneration });
    if (metadataWaiter?.generation === sourceGeneration) {
      const waiter = metadataWaiter;
      metadataWaiter = null;
      waiter.resolve();
    }
  }

  function handleCanPlay() {
    if (!sourceMatches()) return;
    debugPlayback("canplay", { generation: sourceGeneration });
    isLoading.value = false;
  }

  function handleSeeked() {
    if (!sourceMatches()) return;
    currentTimeSec.value = mediaStartSec(activeSnapshot.value) + Math.max(0, Number(audio.currentTime) || 0);
    updateCurrentItemFromTime();
    const waiter = seekWaiter;
    if (!waiter || waiter.generation !== sourceGeneration) return;
    seekWaiter = null;
    debugPlayback("seeked", { generation: sourceGeneration, targetSec: waiter.targetSec, currentTimeSec: audio.currentTime });
    waiter.resolve();
  }

  function handlePlaying() {
    if (!sourceMatches()) return;
    debugPlayback("playing", { generation: sourceGeneration });
    isPlaying.value = true;
    isLoading.value = false;
    startProgressLoop();
  }

  function handlePause() {
    currentTimeSec.value = mediaStartSec(activeSnapshot.value) + Math.max(0, Number(audio.currentTime) || 0);
    isPlaying.value = false;
    stopProgressLoop();
  }

  function handleError() {
    if (!sourceMatches()) return;
    const message = audio.error?.message || t("timelineAudioPlayer.couldNotLoadAudio");
    audioLoadError.value = message;
    isLoading.value = false;
    isPlaying.value = false;
    rejectMetadataWaiter(message);
    rejectSeekWaiter(message);
  }

  function handleEndedEvent() {
    void handleEnded();
  }

  function attachAudioListeners(element: HTMLAudioElement) {
    element.addEventListener("loadedmetadata", handleLoadedMetadata);
    element.addEventListener("canplay", handleCanPlay);
    element.addEventListener("seeked", handleSeeked);
    element.addEventListener("playing", handlePlaying);
    element.addEventListener("pause", handlePause);
    element.addEventListener("ended", handleEndedEvent);
    element.addEventListener("error", handleError);
  }

  function detachAudioListeners(element: HTMLAudioElement) {
    element.removeEventListener("loadedmetadata", handleLoadedMetadata);
    element.removeEventListener("canplay", handleCanPlay);
    element.removeEventListener("seeked", handleSeeked);
    element.removeEventListener("playing", handlePlaying);
    element.removeEventListener("pause", handlePause);
    element.removeEventListener("ended", handleEndedEvent);
    element.removeEventListener("error", handleError);
  }

  attachAudioListeners(audio);

  async function applyManifest(manifest: AudioPlaybackManifest) {
    const previousSnapshot = activeSnapshot.value;
    const previousItem = findItemBySegmentNo(previousSnapshot, currentItemSegmentNo.value)
      ?? findItemByUid(previousSnapshot, scopedSegmentUid);
    const previousRelativeOffsetSec = previousItem
      ? Math.max(0, currentTimeSec.value - Number(previousItem.start_ms) / 1000)
      : 0;
    const sourceWasPaused = audio.paused;

    mediaItems.value = toTimelineMediaItems(manifest);
    if (!mediaItems.value.length) {
      if (!previousSnapshot || sourceWasPaused) clearPlayer();
      return;
    }
    if (!previousSnapshot) {
      currentMediaIndex.value = selectedMediaIndex.value >= 0 ? selectedMediaIndex.value : 0;
      return;
    }

    const latest = latestEquivalentMedia(previousSnapshot);
    if (!latest) {
      if (sourceWasPaused) clearPlayer();
      return;
    }
    if (sameArtifact(previousSnapshot, latest)) {
      activeSnapshot.value = latest;
      currentMediaIndex.value = mediaItems.value.findIndex((media) => mediaIdentity(media) === mediaIdentity(latest));
      currentTimeSec.value = mediaStartSec(latest) + Math.max(0, Number(audio.currentTime) || 0);
      preloadFollowingMedia(latest);
      return;
    }
    if (sourceWasPaused) {
      debugPlayback("manifest-upgrade", {
        fromRevision: previousSnapshot.revision,
        toRevision: latest.revision,
        segmentUid: previousItem?.segment_uid || null,
      });
      await setSource(latest, {
        segmentUid: previousItem?.segment_uid,
        segmentNo: previousItem ? null : getSegmentNo(options.selectedSegment.value),
        relativeOffsetSec: previousRelativeOffsetSec,
      });
    }
  }

  async function loadMediaItems() {
    const bookId = options.bookId.value;
    if (!bookId) {
      mediaItems.value = [];
      return;
    }
    const generation = manifestLoadGeneration + 1;
    manifestLoadGeneration = generation;
    loadingMediaItems.value = true;
    mediaItemsError.value = "";
    try {
      const manifest = await getAudioPlayback(bookId);
      if (generation !== manifestLoadGeneration || bookId !== options.bookId.value) return;
      await applyManifest(manifest);
    } catch (error) {
      console.error(error);
      if (generation !== manifestLoadGeneration) return;
      mediaItemsError.value = error instanceof Error ? error.message : t("timelineAudioPlayer.couldNotLoadChapterPlaybackData");
    } finally {
      if (generation === manifestLoadGeneration) loadingMediaItems.value = false;
    }
  }

  async function play() {
    if (pausedGap) {
      const gap = pausedGap;
      pausedGap = null;
      if (nextMedia.value?.media_uid !== gap.mediaUid) {
        audioLoadError.value = t("timelineAudioPlayer.pausedGapChangedSelectASentence");
        return;
      }
      await transitionToNextMedia(gap.durationMs);
      return;
    }
    const selectedNo = getSegmentNo(options.selectedSegment.value);
    const selectedAvailableMedia = findMediaForSegment(selectedNo);
    let snapshot = activeSnapshot.value;

    if (!snapshot) {
      const initial = selectedAvailableMedia ?? activeMedia.value;
      if (!initial) return;
      await setSource(initial, { segmentNo: selectedNo ?? initial.start_segment_no });
      snapshot = activeSnapshot.value;
    } else if (selectedAvailableMedia && !sameArtifact(snapshot, selectedAvailableMedia)) {
      const activeContainsSelected = Boolean(findItemBySegmentNo(snapshot, selectedNo));
      if (!activeContainsSelected || audio.paused) {
        await setSource(selectedAvailableMedia, { segmentNo: selectedNo });
        snapshot = activeSnapshot.value;
      }
    } else if (audio.paused) {
      const latest = latestEquivalentMedia(snapshot);
      if (latest && !sameArtifact(snapshot, latest)) {
        const oldItem = findItemBySegmentNo(snapshot, currentItemSegmentNo.value);
        const relative = oldItem ? Math.max(0, currentTimeSec.value - Number(oldItem.start_ms) / 1000) : 0;
        await setSource(latest, {
          segmentUid: oldItem?.segment_uid,
          relativeOffsetSec: relative,
        });
        snapshot = activeSnapshot.value;
      }
    }
    if (!snapshot || !expectedSourceUrl) return;
    const currentTarget = findItemBySegmentNo(snapshot, selectedNo ?? currentItemSegmentNo.value);
    if (currentTarget) scopedSegmentUid = currentTarget.segment_uid;
    if (currentTimeSec.value >= durationSec.value - 0.01) {
      await seekToOffset(0);
      if (!activeSnapshot.value || !expectedSourceUrl) return;
    }
    await playCurrentSource();
  }

  function pause() {
    const gap = gapTimer !== null && nextMedia.value ? {
      mediaUid: nextMedia.value.media_uid,
      durationMs: Math.max(0, gapDeadline - performance.now()) * playbackRate.value,
    } : null;
    cancelGap();
    pausedGap = gap;
    isPlaying.value = false;
    audio.pause();
  }

  function clearPlayer() {
    cancelGap();
    sourceGeneration += 1;
    rejectMetadataWaiter(t("timelineAudioPlayer.playerReset"));
    rejectSeekWaiter(t("timelineAudioPlayer.playerReset"));
    stopProgressLoop();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    clearPreloadedMedia();
    expectedSourceUrl = "";
    activeSnapshot.value = null;
    currentTimeSec.value = 0;
    currentMediaIndex.value = null;
    emitPlayingSegment(null);
    scopedSegmentUid = "";
    isPlaying.value = false;
    isLoading.value = false;
  }

  async function seekToOffset(offsetSec: number) {
    cancelGap();
    const referenceMedia = activeSnapshot.value ?? activeMedia.value;
    if (!referenceMedia) return;
    const chapterMediaItems = chapterMediaItemsFor(referenceMedia);
    if (!chapterMediaItems.length) return;
    const chapterDurationSec = Math.max(...chapterMediaItems.map((media) => mediaEndSec(media)));
    const normalizedOffsetSec = Math.max(0, Math.min(chapterDurationSec, Number(offsetSec) || 0));
    const targetMedia = chapterMediaItems.find((media) => normalizedOffsetSec < mediaEndSec(media) - 0.001)
      ?? chapterMediaItems[chapterMediaItems.length - 1];
    const localOffsetSec = Math.max(0, normalizedOffsetSec - mediaStartSec(targetMedia));
    if (metadataWaiter || !activeSnapshot.value || !sameArtifact(activeSnapshot.value, targetMedia)) {
      const resume = !audio.paused;
      await setSource(targetMedia, { absoluteOffsetSec: localOffsetSec, resume });
      return;
    }
    await seekAudioTime(localOffsetSec);
  }

  async function seekByRatio(ratio: number) {
    if (durationSec.value <= 0) return;
    await seekToOffset(Math.max(0, Math.min(1, ratio)) * durationSec.value);
  }

  async function seekBySeconds(deltaSeconds: number) {
    await seekToOffset(currentTimeSec.value + deltaSeconds);
  }

  async function seekToSegment(
    segmentNo: number,
    seekOptions: { preferLatestArtifact?: boolean } = {},
  ) {
    const wasPlaying = isPlaying.value;
    cancelGap();
    const targetMedia = findMediaForSegment(segmentNo);
    if (!targetMedia) {
      pause();
      audioLoadError.value = t("timelineAudioPlayer.noAudioForSentence", segmentNo);
      return;
    }
    audioLoadError.value = "";
    const activeItem = findItemBySegmentNo(activeSnapshot.value, segmentNo);
    const canSeekCurrentSource = Boolean(
      // Supersede a pending initial seek through setSource's generation guard.
      !metadataWaiter
      && activeSnapshot.value
      && activeItem
      && (
        !seekOptions.preferLatestArtifact
        || !targetMedia
        || sameArtifact(activeSnapshot.value, targetMedia)
      ),
    );
    if (activeSnapshot.value && activeItem && canSeekCurrentSource) {
      scopedSegmentUid = activeItem.segment_uid;
      if (!await seekAudioTime(itemLocalStartSec(activeSnapshot.value, activeItem))) return;
      emitPlayingSegment(segmentNo);
      return;
    }
    await setSource(targetMedia, { segmentNo, resume: wasPlaying });
  }

  watch(
    () => options.bookId.value,
    () => {
      manifestLoadGeneration += 1;
      mediaItems.value = [];
      clearPlayer();
      void loadMediaItems();
    },
    { immediate: true },
  );

  watch(() => options.audioRevision.value, () => { void loadMediaItems(); });

  watch(
    [
      () => options.ttsSettings.value.sameSpeakerPauseMs,
      () => options.ttsSettings.value.paragraphBreakPauseMs,
      () => options.ttsSettings.value.speakerChangePauseMs,
    ],
    () => { void loadMediaItems(); },
  );

  watch(volume, (value) => {
    audio.volume = Math.max(0, Math.min(1, Number(value) || 0));
  }, { immediate: true });

  watch(playbackRate, (value) => {
    audio.playbackRate = Math.max(0.5, Math.min(2, Number(value) || 1));
  }, { immediate: true });

  watch(playbackMode, () => {
    const item = findItemBySegmentNo(activeSnapshot.value, currentItemSegmentNo.value);
    scopedSegmentUid = item?.segment_uid || scopedSegmentUid;
  });

  watch(selectedMediaIndex, (index) => {
    if (!activeSnapshot.value && index >= 0) currentMediaIndex.value = index;
  }, { immediate: true });

  onBeforeUnmount(() => {
    manifestLoadGeneration += 1;
    clearPlayer();
    detachAudioListeners(audio);
  });

  return {
    activeMedia,
    audioLoadError,
    canPlaySegment,
    clearPlayer,
    mediaItems,
    mediaItemsError,
    currentItemSegmentNo,
    currentTimeSec,
    durationSec,
    isLoading,
    isPlaying,
    loadingMediaItems,
    nextMedia,
    pause,
    playbackMode,
    playbackRate,
    play,
    reloadMediaItems: loadMediaItems,
    seekByRatio,
    seekBySeconds,
    seekToOffset,
    seekToSegment,
    volume,
  };
}
