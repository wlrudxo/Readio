<script setup lang="ts">
import type { VoiceSourceSet, LibraryVoice, LibraryVoiceClip } from "./voiceTestTypes";
import { useVoiceTestPhrases } from "./useVoiceTestPhrases";
import { useVoiceTestAudio } from "./useVoiceTestAudio";
import { useVoiceTestRegistration } from "./useVoiceTestRegistration";

import { computed, onMounted, ref } from "vue";
import { storeToRefs } from "pinia";
import {
  ArrowDownWideNarrow,
  ArrowUpNarrowWide,
  FlaskConical,
  FolderOpen,
  Import,
  Library,
  LoaderCircle,
  MessageSquareText,
  Pause,
  Play,
  Plus,
  Search,
  Shuffle,
  Trash2,
  X,
} from "lucide-vue-next";
import { apiUrl, extractApiError, fetchJson } from "../../lib/api";
import { invokeElectron } from "../../lib/electronBridge";
import { getTtsModel } from "../../lib/ttsModels";
import { buildTtsSynthesisRequestSettings } from "../../lib/ttsRequest";
import { runTtsStreamJob } from "../../lib/ttsStreamJob";
import { useAppSettingsStore } from "../../store/appSettingsStore";
import { useToastStore } from "../../store/toastStore";
import {
  useVoiceTestStore,
  type VoiceSourceClip,
  type VoiceTestResult,
  type VoiceTestRunResult,
} from "../../store/voiceTestStore";

// ---- Types ----

// ---- Constants ----

const POOL_ID = "test-pool";
// ---- Stores / Emits ----

const emit = defineEmits<{
  "voice-imported": [voiceId: string];
}>();

const toastStore = useToastStore();
const appSettingsStore = useAppSettingsStore();
const voiceTestStore = useVoiceTestStore();

// ---- Source Pool State ----

const sourceSet = ref<VoiceSourceSet | null>(null);
const loadingPool = ref(false);
const importingSourceSet = ref(false);
const deletingClips = ref(false);
const clipOrderAction = ref<"shuffle" | "longest" | "shortest" | null>(null);
const selectedSourceClipIds = ref<Set<string>>(new Set());

const {

  phraseItems,

  loadingPhrases,

  savingPhrases,

  newPhraseText,

  newPhraseNote,

  newPhraseInputEl,

  phraseModalOpen,

  loadPhrases,

  addPhrase,

  removePhrase,

  setPhraseEnabled,

  setPhraseText,

  setPhraseNote,

  selectAllPhrases,

  deselectAllPhrases,

} = useVoiceTestPhrases();

// ---- Register-to-library Dialog State ----

// ---- Add-from-library Dialog State ----

const libraryOpen = ref(false);
const libraryVoices = ref<LibraryVoice[]>([]);
const libraryLoading = ref(false);
const librarySearch = ref("");
const librarySelectedIds = ref<Set<string>>(new Set());
const addingLibrary = ref(false);

// ---- Test Run State ----
// voiceTestRun lives in a store so the generated samples survive leaving/returning to
// the tab; it clears only via 비우기 or app restart.

const generatingVoiceTest = ref(false);
const { voiceTestRun } = storeToRefs(voiceTestStore);

const { playingAudioKey, stopActiveAudio, toggleAudio } = useVoiceTestAudio();

// ---- Computed ----

const sourceClips = computed(() => sourceSet.value?.clips ?? []);
const filterExtremeImportDurations = computed(
  () => appSettingsStore.appSettings.voiceImportFilterExtremeDurations,
);

const selectedSourceClips = computed(() => {
  const selected = selectedSourceClipIds.value;
  return sourceClips.value.filter((clip) => selected.has(clip.id));
});

const selectedReferenceDurationSec = computed(() =>
  selectedSourceClips.value.reduce((total, clip) => total + Number(clip.duration_sec ?? 0), 0),
);

const configuredMaxRefSeconds = computed(() => Number(appSettingsStore.appSettings.tts.maxRefSeconds ?? 120));

const effectiveReferenceDurationSec = computed(() =>
  Math.min(selectedReferenceDurationSec.value, configuredMaxRefSeconds.value),
);

const {

  importingVoice,

  registerOpen,

  registerKey,

  registerName,

  registerKeyInputEl,

  registerTargetMode,

  registerWriteMode,

  registerExistingVoiceId,

  registerLibraryVoices,

  registerLibraryLoading,

  selectedRegisterVoice,

  registerKeyConflict,

  canConfirmRegister,

  openRegisterDialog,

  selectNewRegisterMode,

  confirmRegister,

} = useVoiceTestRegistration({
  sourceSet, selectedSourceClips, clearSourceClipsAfterRegistration,
  onImported: (id) => emit("voice-imported", id),
});

const selectedPhraseItems = computed(() =>
  phraseItems.value.filter((phrase) => phrase.enabled && phrase.text.trim()),
);

const selectedPhraseTexts = computed(() => selectedPhraseItems.value.map((phrase) => phrase.text.trim()));

const enabledPhraseCount = computed(() => selectedPhraseTexts.value.length);

const phraseGroups = computed(() => {
  if (!voiceTestRun.value) return [];
  return voiceTestRun.value.texts.map((text, textIndex) => ({
    textIndex,
    text,
    note: voiceTestRun.value!.phrase_notes?.[textIndex]
      ?? phraseItems.value.find((phrase) => phrase.text.trim() === text.trim())?.note
      ?? "",
    result: voiceTestRun.value!.results.find((r) => r.text_index === textIndex),
  }));
});

// ---- Phrase Library Functions ----

// ---- Source Pool Functions ----

function encodePath(path: string) {
  return path.split("/").map((part) => encodeURIComponent(part)).join("/");
}

function sourceClipAudioUrl(clip: VoiceSourceClip) {
  if (!sourceSet.value) return "";
  return apiUrl(
    `/voices/test-source-sets/${encodeURIComponent(sourceSet.value.id)}/audio/${encodePath(clip.relative_path)}`,
  );
}

function formatDuration(value: number | null | undefined) {
  const n = Number(value);
  return Number.isFinite(n) ? `${n.toFixed(1)}s` : "-";
}

function genderLabel(gender: string) {
  if (gender === "female") return "여성";
  if (gender === "male") return "남성";
  if (gender === "other") return "기타";
  return "미지정";
}

function isSourceClipSelected(id: string) {
  return selectedSourceClipIds.value.has(id);
}

function setSourceClipSelected(id: string, selected: boolean) {
  const next = new Set(selectedSourceClipIds.value);
  if (selected) next.add(id); else next.delete(id);
  selectedSourceClipIds.value = next;
}

function selectAllSourceClips() {
  selectedSourceClipIds.value = new Set(sourceClips.value.map((clip) => clip.id));
}

function clearSelectedSourceClips() {
  selectedSourceClipIds.value = new Set();
}

function pruneSelection(clips: VoiceSourceClip[]) {
  const valid = new Set(clips.map((clip) => clip.id));
  const next = new Set([...selectedSourceClipIds.value].filter((id) => valid.has(id)));
  selectedSourceClipIds.value = next;
}

async function persistSourceClipOrder(
  orderedClips: VoiceSourceClip[],
  action: "shuffle" | "longest" | "shortest",
  failureMessage: string,
) {
  const currentSourceSet = sourceSet.value;
  if (!currentSourceSet || currentSourceSet.clips.length < 2 || clipOrderAction.value) return;

  const selected = selectedSourceClipIds.value;
  clipOrderAction.value = action;
  try {
    const payload = await fetchJson<VoiceSourceSet>(
      `/voices/test-source-sets/${encodeURIComponent(currentSourceSet.id)}/clips/order`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: orderedClips.map((clip) => clip.id) }),
      },
      failureMessage,
    );
    sourceSet.value = payload;
    selectedSourceClipIds.value = new Set(
      payload.clips.filter((clip) => selected.has(clip.id)).map((clip) => clip.id),
    );
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : failureMessage,
      durationMs: 3200,
    });
  } finally {
    clipOrderAction.value = null;
  }
}

async function shuffleSourceClips() {
  const currentSourceSet = sourceSet.value;
  if (!currentSourceSet || currentSourceSet.clips.length < 2 || clipOrderAction.value) return;

  const shuffled = [...currentSourceSet.clips];
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  if (shuffled.every((clip, index) => clip.id === currentSourceSet.clips[index]?.id)) {
    shuffled.push(shuffled.shift()!);
  }

  await persistSourceClipOrder(shuffled, "shuffle", "음원 순서를 섞지 못했습니다.");
}

async function sortSourceClipsByDuration(direction: "longest" | "shortest") {
  const currentSourceSet = sourceSet.value;
  if (!currentSourceSet || currentSourceSet.clips.length < 2 || clipOrderAction.value) return;

  const originalOrder = new Map(currentSourceSet.clips.map((clip, index) => [clip.id, index]));
  const sorted = [...currentSourceSet.clips].sort((left, right) => {
    const leftDuration = left.duration_sec == null ? Number.NaN : Number(left.duration_sec);
    const rightDuration = right.duration_sec == null ? Number.NaN : Number(right.duration_sec);
    const leftKnown = Number.isFinite(leftDuration);
    const rightKnown = Number.isFinite(rightDuration);
    if (leftKnown !== rightKnown) return leftKnown ? -1 : 1;
    if (!leftKnown) return (originalOrder.get(left.id) ?? 0) - (originalOrder.get(right.id) ?? 0);
    const durationOrder = direction === "longest"
      ? rightDuration - leftDuration
      : leftDuration - rightDuration;
    return durationOrder || (originalOrder.get(left.id) ?? 0) - (originalOrder.get(right.id) ?? 0);
  });

  const failureMessage = direction === "longest"
    ? "음원을 긴 순으로 정렬하지 못했습니다."
    : "음원을 짧은 순으로 정렬하지 못했습니다.";
  await persistSourceClipOrder(sorted, direction, failureMessage);
}

// ---- Audio Playback ----

function toggleSourceAudio(clip: VoiceSourceClip) {
  toggleAudio(`src:${clip.id}`, sourceClipAudioUrl(clip));
}

function voiceTestResultAudioUrl(result: VoiceTestResult) {
  if (!voiceTestRun.value) return "";
  return apiUrl(
    `/voices/test-runs/${encodeURIComponent(voiceTestRun.value.id)}/audio/${encodePath(result.audio_path)}`,
  );
}

function toggleResultAudio(result: VoiceTestResult) {
  toggleAudio(`res:${result.text_index}`, voiceTestResultAudioUrl(result));
}

// ---- API Functions ----

async function loadPool() {
  loadingPool.value = true;
  try {
    const response = await fetch(apiUrl(`/voices/test-source-sets/${encodeURIComponent(POOL_ID)}`));
    if (response.status === 404) {
      sourceSet.value = null;
      selectedSourceClipIds.value = new Set();
      return;
    }
    if (!response.ok) {
      throw new Error(await extractApiError(response, "음원 목록을 불러오지 못했습니다."));
    }
    const payload = (await response.json()) as VoiceSourceSet;
    sourceSet.value = payload;
    selectAllSourceClips();
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음원 목록을 불러오지 못했습니다.",
      durationMs: 3600,
    });
  } finally {
    loadingPool.value = false;
  }
}

async function pickAndImportSourceFiles() {
  await pickAndImportSourcePaths(
    "dialog:pick-audio-files",
    "선택한 파일에서 지원되는 음성을 찾지 못했습니다.",
  );
}

async function pickAndImportSourceFolder() {
  await pickAndImportSourcePaths(
    "dialog:pick-audio-folder-files",
    "선택한 폴더 바로 아래에 지원되는 음성 파일이 없습니다.",
  );
}

async function pickAndImportSourcePaths(channel: string, emptyMessage: string) {
  let filePaths: string[] | null;
  try {
    filePaths = await invokeElectron<string[] | null>(channel);
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음원 위치를 열지 못했습니다.",
      durationMs: 3600,
    });
    return;
  }
  if (!filePaths) return;
  if (filePaths.length === 0) {
    toastStore.pushToast({
      type: "warning",
      message: emptyMessage,
      durationMs: 3200,
    });
    return;
  }
  importingSourceSet.value = true;
  try {
    const payload = await fetchJson<VoiceSourceSet>(
      "/voices/test-source-sets/import-files",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_paths: filePaths,
          source_set_id: POOL_ID,
          filter_extreme_durations: filterExtremeImportDurations.value,
        }),
      },
      "음원 가져오기에 실패했습니다.",
    );
    sourceSet.value = payload;
    selectAllSourceClips();
    const skipped = Number(payload.skipped_count ?? 0);
    const filtered = Number(payload.filtered_count ?? 0);
    const imported = Number(payload.imported_count ?? 0);
    const filteredSeconds = Number(payload.filtered_duration_sec ?? 0);
    const msg = filtered > 0
      ? `${imported}개 추가 · 길이 조건으로 ${filtered}개(${filteredSeconds.toFixed(1)}초) 제외`
      : skipped > 0
        ? `${imported}개를 추가하고 ${skipped}개를 건너뛰었습니다.`
        : `레퍼런스 클립 ${imported}개를 추가했습니다.`;
    toastStore.pushToast({ type: "success", message: msg, durationMs: 2600 });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음원 가져오기에 실패했습니다.",
      durationMs: 4200,
    });
  } finally {
    importingSourceSet.value = false;
  }
}

// ---- Add from library ----

const filteredLibraryVoices = computed(() => {
  const query = librarySearch.value.trim().toLowerCase();
  if (!query) return libraryVoices.value;
  return libraryVoices.value.filter((voice) =>
    [voice.display_name, voice.id, voice.work, genderLabel(voice.gender), ...(voice.tags ?? [])].join(" ").toLowerCase().includes(query),
  );
});

async function toggleLibraryPreview(id: string) {
  const key = `lib:${id}`;
  if (playingAudioKey.value === key) {
    stopActiveAudio();
    return;
  }
  try {
    const payload = await fetchJson<{ item: { clips?: LibraryVoiceClip[] } }>(
      `/voices/library/${encodeURIComponent(id)}`,
      undefined,
      "음성 클립을 불러오지 못했습니다.",
    );
    const clip = payload.item.clips?.find((item) => item.enabled && item.file_exists);
    if (!clip) throw new Error("재생 가능한 활성 클립이 없습니다.");
    toggleAudio(key, apiUrl(`/voices/library/${encodeURIComponent(id)}/clips/${encodeURIComponent(clip.clip_uid)}/audio`));
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음성 클립을 불러오지 못했습니다.",
      durationMs: 3000,
    });
  }
}

function isLibrarySelected(id: string) {
  return librarySelectedIds.value.has(id);
}

function setLibrarySelected(id: string, selected: boolean) {
  const next = new Set(librarySelectedIds.value);
  if (selected) next.add(id); else next.delete(id);
  librarySelectedIds.value = next;
}

async function openLibraryDialog() {
  libraryOpen.value = true;
  librarySelectedIds.value = new Set();
  librarySearch.value = "";
  libraryLoading.value = true;
  try {
    const payload = await fetchJson<{ items?: LibraryVoice[] }>(
      "/voices/library",
      undefined,
      "음성함을 불러오지 못했습니다.",
    );
    libraryVoices.value = (payload.items ?? []).filter((voice) => voice.ready);
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음성함을 불러오지 못했습니다.",
      durationMs: 3600,
    });
  } finally {
    libraryLoading.value = false;
  }
}

async function confirmAddLibrary() {
  const voiceIds = [...librarySelectedIds.value];
  if (voiceIds.length === 0 || addingLibrary.value) return;
  addingLibrary.value = true;
  try {
    const payload = await fetchJson<VoiceSourceSet>(
      `/voices/test-source-sets/${encodeURIComponent(POOL_ID)}/add-from-library`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ voice_ids: voiceIds }),
      },
      "라이브러리 음성 추가에 실패했습니다.",
    );
    sourceSet.value = payload;
    selectAllSourceClips();
    stopActiveAudio();
    libraryOpen.value = false;
    toastStore.pushToast({
      type: "success",
      message: `라이브러리 음성 ${voiceIds.length}개를 추가했습니다.`,
      durationMs: 2400,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "라이브러리 음성 추가에 실패했습니다.",
      durationMs: 3600,
    });
  } finally {
    addingLibrary.value = false;
  }
}

async function deleteClips(clipIds: string[]) {
  if (!sourceSet.value || clipIds.length === 0 || deletingClips.value) return;
  const sourceSetId = sourceSet.value.id;
  deletingClips.value = true;
  stopActiveAudio();
  try {
    const payload = await fetchJson<VoiceSourceSet>(
      `/voices/test-source-sets/${encodeURIComponent(sourceSetId)}/delete-clips`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: clipIds }),
      },
      "음원 삭제에 실패했습니다.",
    );
    sourceSet.value = payload;
    pruneSelection(payload.clips);
    toastStore.pushToast({
      type: "success",
      message: `클립 ${clipIds.length}개를 삭제했습니다.`,
      durationMs: 2200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음원 삭제에 실패했습니다.",
      durationMs: 3600,
    });
  } finally {
    deletingClips.value = false;
  }
}

function deleteSelectedClips() {
  void deleteClips([...selectedSourceClipIds.value]);
}

function deleteOneClip(clip: VoiceSourceClip) {
  void deleteClips([clip.id]);
}

async function clearSourceClipsAfterRegistration() {
  const currentSourceSet = sourceSet.value;
  const clipIds = sourceClips.value.map((clip) => clip.id);
  if (!currentSourceSet || clipIds.length === 0) return true;
  stopActiveAudio();
  try {
    const payload = await fetchJson<VoiceSourceSet>(
      `/voices/test-source-sets/${encodeURIComponent(currentSourceSet.id)}/delete-clips`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: clipIds }),
      },
      "등록한 음원 목록을 비우지 못했습니다.",
    );
    sourceSet.value = payload;
    selectedSourceClipIds.value = new Set();
    return true;
  } catch (error) {
    toastStore.pushToast({
      type: "warning",
      message: error instanceof Error ? `음성함 등록은 완료됐지만 음원 목록 정리에 실패했습니다: ${error.message}` : "음성함 등록은 완료됐지만 음원 목록을 비우지 못했습니다.",
      durationMs: 4200,
    });
    return false;
  }
}

async function generateVoiceTestRun() {
  if (
    !sourceSet.value
    || selectedSourceClipIds.value.size === 0
    || selectedPhraseTexts.value.length === 0
  ) {
    toastStore.pushToast({ type: "warning", message: "레퍼런스 음원과 문장을 선택하세요.", durationMs: 3000 });
    return;
  }
  const phraseSnapshot = selectedPhraseItems.value.map((phrase) => ({
    text: phrase.text.trim(),
    note: phrase.note.trim(),
  }));
  generatingVoiceTest.value = true;
  try {
    const tts = appSettingsStore.appSettings.tts;
    const streamJob = await runTtsStreamJob<VoiceTestRunResult>({
      endpoint: "/voices/test-runs/stream",
      title: "음원 테스트 생성",
      initialDetail: "테스트 생성 준비 중",
      total: phraseSnapshot.length,
      errorPrefix: "음원 테스트 생성 실패",
      errorMessage: "음원 테스트 생성에 실패했습니다.",
      progressDetail: () => "테스트 음성 합성 중",
      request: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_set_id: sourceSet.value.id,
          clip_ids: [...selectedSourceClipIds.value],
          texts: phraseSnapshot.map((phrase) => phrase.text),
          ...buildTtsSynthesisRequestSettings(tts),
          irodori_worker_count: tts.irodoriWorkerCount,
        }),
      },
    });
    if (!streamJob.result) throw new Error("음원 테스트 생성 결과가 없습니다.");
    voiceTestRun.value = {
      ...streamJob.result,
      phrase_notes: phraseSnapshot.map((phrase) => phrase.note),
    };
    streamJob.finish("음원 테스트 생성 완료");
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "음원 테스트 생성에 실패했습니다.",
      durationMs: 4600,
    });
  } finally {
    generatingVoiceTest.value = false;
  }
}

function clearVoiceTestRun() {
  stopActiveAudio();
  voiceTestStore.clear();
}

// ---- Mount ----

onMounted(() => {
  void loadPool();
  void loadPhrases();
});

</script>

<template>
  <div class="mt-4 grid min-h-0 flex-1 grid-cols-[minmax(24rem,0.8fr)_minmax(34rem,1.4fr)] gap-4">
    <!-- ── Column 1: Test Sources + Run config ── -->
    <section class="flex min-h-0 flex-col overflow-hidden rounded-lg border border-border/70 bg-card/80">
      <div class="space-y-3 border-b border-border/70 p-4">
        <div class="flex items-center justify-between gap-2">
          <p class="text-xs font-semibold text-muted-foreground">
            음원 {{ sourceClips.length }}개 · {{ selectedSourceClipIds.size }}개 선택
          </p>
          <div class="flex items-center gap-1">
            <button
              type="button"
              class="inline-flex size-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-card text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="sourceClips.length < 2 || clipOrderAction !== null"
              title="음원 순서 무작위로 섞기"
              aria-label="음원 순서 무작위로 섞기"
              @click="shuffleSourceClips"
            >
              <LoaderCircle v-if="clipOrderAction === 'shuffle'" :size="13" class="animate-spin" />
              <Shuffle v-else :size="13" />
            </button>
            <button
              type="button"
              class="inline-flex size-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-card text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="sourceClips.length < 2 || clipOrderAction !== null"
              title="길이 긴 순으로 정렬"
              aria-label="길이 긴 순으로 정렬"
              @click="sortSourceClipsByDuration('longest')"
            >
              <LoaderCircle v-if="clipOrderAction === 'longest'" :size="13" class="animate-spin" />
              <ArrowDownWideNarrow v-else :size="13" />
            </button>
            <button
              type="button"
              class="inline-flex size-7 shrink-0 items-center justify-center rounded-md border border-border/70 bg-card text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="sourceClips.length < 2 || clipOrderAction !== null"
              title="길이 짧은 순으로 정렬"
              aria-label="길이 짧은 순으로 정렬"
              @click="sortSourceClipsByDuration('shortest')"
            >
              <LoaderCircle v-if="clipOrderAction === 'shortest'" :size="13" class="animate-spin" />
              <ArrowUpNarrowWide v-else :size="13" />
            </button>
          </div>
        </div>
        <div class="flex gap-2">
          <button
            type="button"
            class="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-md border border-border/70 bg-card px-3 text-xs font-semibold text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="addingLibrary"
            title="검증된 라이브러리 음성에서 추가"
            @click="openLibraryDialog"
          >
            <Library :size="13" />
            라이브러리
          </button>
          <button
            type="button"
            class="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="importingSourceSet"
            title="오디오 파일을 여러 개 골라 추가"
            @click="pickAndImportSourceFiles"
          >
            <LoaderCircle v-if="importingSourceSet" :size="13" class="animate-spin" />
            <Import v-else :size="13" />
            파일 선택
          </button>
          <button
            type="button"
            class="inline-flex h-9 flex-1 items-center justify-center gap-1.5 rounded-md border border-primary/30 bg-card px-3 text-xs font-semibold text-primary hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="importingSourceSet"
            title="선택한 폴더 바로 아래의 음성 파일을 추가"
            @click="pickAndImportSourceFolder"
          >
            <LoaderCircle v-if="importingSourceSet" :size="13" class="animate-spin" />
            <FolderOpen v-else :size="13" />
            폴더 선택
          </button>
        </div>

        <div class="flex gap-2">
          <button
            type="button"
            class="h-8 flex-1 rounded-md border border-border/70 bg-card px-2 text-xs font-semibold text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="sourceClips.length === 0"
            @click="selectAllSourceClips"
          >
            전체 선택
          </button>
          <button
            type="button"
            class="h-8 flex-1 rounded-md border border-border/70 bg-card px-2 text-xs font-semibold text-foreground hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="selectedSourceClipIds.size === 0"
            @click="clearSelectedSourceClips"
          >
            선택 해제
          </button>
          <button
            type="button"
            class="inline-flex h-8 items-center gap-1 rounded-md border border-destructive/20 bg-card px-2.5 text-xs font-semibold text-destructive hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="deletingClips || selectedSourceClipIds.size === 0"
            @click="deleteSelectedClips"
          >
            <LoaderCircle v-if="deletingClips" :size="12" class="animate-spin" />
            <Trash2 v-else :size="12" />
            선택 삭제
          </button>
        </div>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto p-3">
        <div
          v-if="loadingPool"
          class="flex items-center justify-center gap-2 p-6 text-sm text-muted-foreground"
        >
          <LoaderCircle :size="15" class="animate-spin" /> 불러오는 중…
        </div>
        <div
          v-else-if="sourceClips.length === 0"
          class="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground"
        >
          "파일 선택" 또는 "폴더 선택"으로 음원을 추가하세요.
        </div>
        <div v-else class="space-y-2">
          <div
            v-for="clip in sourceClips"
            :key="clip.id"
            class="rounded-lg border bg-card p-3 transition-colors"
            :class="isSourceClipSelected(clip.id) ? 'border-primary/40' : 'border-border/70'"
          >
            <div class="flex items-center gap-2">
              <label class="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5">
                <input
                  type="checkbox"
                  class="size-4 shrink-0"
                  :checked="isSourceClipSelected(clip.id)"
                  @change="setSourceClipSelected(clip.id, ($event.target as HTMLInputElement).checked)"
                >
                <div class="min-w-0 flex-1">
                  <p class="truncate text-sm font-semibold text-foreground">{{ clip.label }}</p>
                  <p v-if="clip.folder" class="mt-0.5 truncate text-xs text-muted-foreground">{{ clip.folder }}</p>
                </div>
              </label>
              <button
                type="button"
                class="inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded-md border border-border/70 bg-card px-2 text-xs tabular-nums text-foreground hover:bg-muted"
                @click="toggleSourceAudio(clip)"
              >
                <Pause v-if="playingAudioKey === `src:${clip.id}`" :size="12" class="text-primary" />
                <Play v-else :size="12" />
                {{ formatDuration(clip.duration_sec) }}
              </button>
              <button
                type="button"
                class="inline-flex size-7 items-center justify-center rounded-md border border-destructive/20 bg-card text-destructive hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="deletingClips"
                title="이 음원 삭제"
                @click="deleteOneClip(clip)"
              >
                <Trash2 :size="12" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Test actions -->
      <div class="space-y-2 border-t border-border/70 p-3">
        <button
          type="button"
          class="flex w-full items-center justify-between gap-2 rounded-md border border-border/70 bg-card px-3 py-2 text-xs font-semibold text-foreground hover:bg-muted"
          @click="phraseModalOpen = true"
        >
          <span class="inline-flex items-center gap-1.5">
            <MessageSquareText :size="14" />
            대표 문구 {{ enabledPhraseCount }}개 선택됨
          </span>
          <span class="text-muted-foreground">관리</span>
        </button>
        <div class="grid grid-cols-3 divide-x divide-border/70 rounded-md bg-muted/50 py-2 text-center">
          <div class="px-2">
            <p class="text-[10px] font-semibold text-muted-foreground">선택 음원</p>
            <p class="mt-0.5 text-sm font-bold tabular-nums text-foreground">{{ selectedSourceClipIds.size }}개</p>
          </div>
          <div class="px-2">
            <p class="text-[10px] font-semibold text-muted-foreground">실사용 길이</p>
            <p class="mt-0.5 text-sm font-bold tabular-nums text-foreground">{{ formatDuration(effectiveReferenceDurationSec) }}</p>
            <p v-if="selectedReferenceDurationSec > configuredMaxRefSeconds" class="text-[10px] tabular-nums text-muted-foreground">전체 {{ formatDuration(selectedReferenceDurationSec) }}</p>
          </div>
          <div class="px-2">
            <p class="text-[10px] font-semibold text-muted-foreground">생성 문구</p>
            <p class="mt-0.5 text-sm font-bold tabular-nums text-foreground">{{ enabledPhraseCount }}개</p>
          </div>
        </div>
        <p class="text-xs text-muted-foreground">{{ getTtsModel(appSettingsStore.appSettings.tts.checkpoint).label }} · {{ appSettingsStore.appSettings.tts.numSteps }} steps</p>
        <button
          type="button"
          class="inline-flex h-10 w-full items-center justify-center gap-2 rounded-md bg-primary text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="generatingVoiceTest || selectedSourceClipIds.size === 0 || enabledPhraseCount === 0"
          @click="generateVoiceTestRun"
        >
          <LoaderCircle v-if="generatingVoiceTest" :size="15" class="animate-spin" />
          <FlaskConical v-else :size="15" />
          {{ generatingVoiceTest ? "생성 중..." : "테스트 생성" }}
        </button>
        <button
          type="button"
          class="inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-md border border-primary/30 bg-primary/5 px-3 text-xs font-semibold text-primary hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-50"
          :disabled="importingVoice || selectedSourceClipIds.size === 0"
          @click="openRegisterDialog"
        >
          <Plus :size="13" />
          선택 묶음을 음성함에 등록
        </button>
      </div>
    </section>

    <!-- ── Column 2: Generated Results ── -->
    <section class="flex min-h-0 flex-col overflow-hidden rounded-lg border border-border/70 bg-card/80">
      <div class="flex shrink-0 items-center gap-3 border-b border-border/70 px-4 py-3">
        <h3 class="text-base font-bold text-foreground">테스트 결과</h3>
        <span v-if="voiceTestRun" class="text-sm text-muted-foreground">
          레퍼런스 {{ voiceTestRun.selected_clips.length }}개 · 실사용 {{ formatDuration(voiceTestRun.effective_reference_seconds) }}
          · 결과 {{ voiceTestRun.texts.length }}개
        </span>
        <button
          v-if="voiceTestRun"
          type="button"
          class="ml-auto inline-flex h-8 items-center gap-1.5 rounded-md border border-border/70 bg-card px-3 text-sm font-semibold text-muted-foreground hover:bg-muted hover:text-foreground"
          title="테스트 결과 비우기"
          @click="clearVoiceTestRun"
        >
          <Trash2 :size="14" />
          비우기
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <!-- Empty state -->
        <div
          v-if="!voiceTestRun"
          class="flex h-full items-center justify-center p-8 text-center"
        >
          <div>
            <FlaskConical :size="36" class="mx-auto mb-3 text-muted-foreground/30" />
            <p class="text-base font-semibold text-muted-foreground">테스트 결과 없음</p>
            <p class="mt-1 text-sm text-muted-foreground/70">선택한 레퍼런스 음원을 하나로 묶어<br>문구별 음성을 생성합니다.</p>
          </div>
        </div>

        <!-- Phrase-grouped results -->
        <div v-else class="divide-y divide-border/50">
          <div
            v-for="group in phraseGroups"
            :key="group.textIndex"
            class="flex items-center gap-2.5 px-4 py-3"
          >
            <span class="inline-flex size-8 shrink-0 items-center justify-center rounded-md bg-muted text-xs font-bold text-foreground">
              {{ group.textIndex + 1 }}
            </span>
            <button
              v-if="group.result"
              type="button"
              class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border px-2.5 text-xs font-semibold transition-colors"
              :class="
                playingAudioKey === `res:${group.result.text_index}`
                  ? 'border-primary bg-primary/8 text-primary'
                  : 'border-border/70 bg-card text-foreground hover:border-primary/40 hover:bg-muted'
              "
              :title="`${group.textIndex + 1}번 테스트 음성 재생`"
              @click="toggleResultAudio(group.result)"
            >
              <Pause
                v-if="playingAudioKey === `res:${group.result.text_index}`"
                :size="14"
              />
              <Play v-else :size="14" />
              <span class="text-muted-foreground">{{ formatDuration(group.result.duration_sec) }}</span>
            </button>
            <span v-else class="inline-flex h-8 shrink-0 items-center rounded-md border border-border/70 px-2.5 text-xs text-muted-foreground">
              결과 없음
            </span>
            <p class="min-w-0 flex-1 text-sm leading-6 text-foreground/80">{{ group.text }}</p>
            <span v-if="group.note" class="shrink-0 rounded-full border border-primary/20 bg-primary/8 px-2.5 py-1 text-xs font-semibold text-primary">{{ group.note }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Phrase management modal ── -->
    <Teleport to="body">
      <div
        v-if="phraseModalOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-6"
        @click.self="phraseModalOpen = false"
      >
        <div class="flex max-h-[80vh] w-full max-w-3xl flex-col overflow-hidden rounded-lg border border-border/70 bg-card shadow-xl">
          <div class="flex shrink-0 items-center justify-between gap-3 border-b border-border/70 px-5 py-4">
            <div class="flex items-center gap-2">
              <h3 class="text-base font-bold text-foreground">대표 문구 관리</h3>
              <span v-if="savingPhrases" class="inline-flex items-center gap-1 text-xs text-muted-foreground"><LoaderCircle :size="12" class="animate-spin" /> Git 설정 저장 중</span>
            </div>
            <div class="flex items-center gap-1.5">
              <button
                type="button"
                class="h-7 min-w-14 whitespace-nowrap rounded-md border border-border/70 bg-card px-3 text-xs font-semibold text-foreground hover:bg-muted"
                @click="selectAllPhrases"
              >
                전체
              </button>
              <button
                type="button"
                class="h-7 min-w-14 whitespace-nowrap rounded-md border border-border/70 bg-card px-3 text-xs font-semibold text-foreground hover:bg-muted"
                @click="deselectAllPhrases"
              >
                해제
              </button>
              <button
                type="button"
                class="ml-1 inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
                @click="phraseModalOpen = false"
              >
                <X :size="16" />
              </button>
            </div>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto p-4">
            <div
              v-if="loadingPhrases"
              class="flex items-center justify-center gap-2 p-6 text-sm text-muted-foreground"
            >
              <LoaderCircle :size="15" class="animate-spin" /> 대표 문구 불러오는 중
            </div>
            <div
              v-else-if="phraseItems.length === 0"
              class="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground"
            >
              아래에서 문구를 추가하세요.
            </div>
            <div v-else class="space-y-1.5">
              <div
                v-for="phrase in phraseItems"
                :key="phrase.id"
                class="flex items-start gap-2 rounded-lg border px-3 py-2 transition-colors"
                :class="phrase.enabled ? 'border-primary/30' : 'border-border/60 opacity-60'"
              >
                <input
                  type="checkbox"
                  class="mt-0.5 size-4 shrink-0"
                  :checked="phrase.enabled"
                  @change="setPhraseEnabled(phrase.id, ($event.target as HTMLInputElement).checked)"
                >
                <textarea
                  rows="1"
                  class="min-h-5 max-h-10 min-w-0 flex-1 resize-none overflow-y-auto bg-transparent text-xs leading-5 text-foreground focus:outline-none [field-sizing:content]"
                  :value="phrase.text"
                  @change="setPhraseText(phrase.id, ($event.target as HTMLTextAreaElement).value)"
                />
                <input
                  type="text"
                  class="h-7 w-40 shrink-0 rounded-md border border-border/70 bg-card px-2 text-xs text-foreground placeholder:text-muted-foreground"
                  :value="phrase.note"
                  placeholder="간단한 메모"
                  @change="setPhraseNote(phrase.id, ($event.target as HTMLInputElement).value)"
                >
                <button
                  type="button"
                  class="mt-0.5 shrink-0 text-muted-foreground hover:text-destructive"
                  @click="removePhrase(phrase.id)"
                >
                  <X :size="13" />
                </button>
              </div>
            </div>
          </div>

          <div class="shrink-0 border-t border-border/70 p-4">
            <div class="grid grid-cols-[minmax(0,1fr)_10rem_auto] gap-2">
              <input
                ref="newPhraseInputEl"
                v-model="newPhraseText"
                type="text"
                class="h-9 min-w-0 flex-1 rounded-md border border-input bg-background px-3 text-xs placeholder:text-muted-foreground"
                placeholder="새 문구 입력 (Enter)"
                @keyup.enter="addPhrase"
              >
              <input
                v-model="newPhraseNote"
                type="text"
                class="h-9 min-w-0 rounded-md border border-input bg-background px-3 text-xs placeholder:text-muted-foreground"
                placeholder="간단한 메모"
                @keyup.enter="addPhrase"
              >
              <button
                type="button"
                class="inline-flex h-9 shrink-0 items-center gap-1 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="!newPhraseText.trim()"
                @click="addPhrase"
              >
                <Plus :size="13" />
                추가
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Register-to-library modal ── -->
    <Teleport to="body">
      <div
        v-if="registerOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-6"
        @click.self="registerOpen = false"
      >
        <div class="w-full max-w-md rounded-lg border border-border/70 bg-card p-5 shadow-xl">
          <div class="flex items-start justify-between gap-3">
            <div>
              <h3 class="text-base font-bold text-foreground">음성함에 등록</h3>
              <p class="mt-1 text-xs text-muted-foreground">
                선택한 {{ selectedSourceClips.length }}개 클립을 하나의 캐릭터 음성으로 등록합니다.
              </p>
            </div>
            <button
              type="button"
              class="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
              @click="registerOpen = false"
            >
              <X :size="16" />
            </button>
          </div>

          <div class="mt-4 grid grid-cols-2 rounded-lg bg-muted p-1">
            <button
              type="button"
              class="h-9 rounded-md text-xs font-semibold transition-colors"
              :class="registerTargetMode === 'existing' ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground'"
              :disabled="registerLibraryLoading || registerLibraryVoices.length === 0"
              @click="registerTargetMode = 'existing'"
            >
              기존 음성에 반영
            </button>
            <button
              type="button"
              class="h-9 rounded-md text-xs font-semibold transition-colors"
              :class="registerTargetMode === 'new' ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground'"
              @click="selectNewRegisterMode"
            >
              새 음성 만들기
            </button>
          </div>

          <div v-if="registerLibraryLoading" class="mt-4 flex items-center justify-center gap-2 py-6 text-sm text-muted-foreground">
            <LoaderCircle :size="15" class="animate-spin" /> 음성함 불러오는 중…
          </div>

          <div v-else-if="registerTargetMode === 'existing'" class="mt-4 space-y-3">
            <label class="block space-y-1.5">
              <span class="text-[11px] font-bold uppercase tracking-wide text-muted-foreground">기존 음성</span>
              <select
                v-model="registerExistingVoiceId"
                class="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary"
              >
                <option value="" disabled>반영할 음성을 선택하세요</option>
                <option v-for="voice in registerLibraryVoices" :key="voice.id" :value="voice.id">
                  {{ voice.display_name }} · {{ voice.id }} ({{ voice.clip_count }}개)
                </option>
              </select>
            </label>

            <div v-if="selectedRegisterVoice" class="rounded-lg border border-border/70 p-3">
              <p class="text-xs font-semibold text-foreground">{{ selectedRegisterVoice.display_name }}</p>
              <p class="mt-0.5 font-mono text-[11px] text-muted-foreground">{{ selectedRegisterVoice.id }}</p>
              <div class="mt-2 flex flex-wrap gap-1">
                <span v-if="selectedRegisterVoice.work" class="rounded bg-primary/10 px-1.5 py-0.5 text-[11px] font-medium text-primary">작품 · {{ selectedRegisterVoice.work }}</span>
                <span class="rounded bg-info-soft px-1.5 py-0.5 text-[11px] font-medium text-info">성별 · {{ genderLabel(selectedRegisterVoice.gender) }}</span>
                <span
                  v-for="tag in selectedRegisterVoice.tags"
                  :key="tag"
                  class="rounded bg-primary/8 px-1.5 py-0.5 text-[11px] font-medium text-primary"
                >
                  {{ tag }}
                </span>
              </div>
            </div>

            <div class="grid grid-cols-2 gap-2">
              <label
                class="cursor-pointer rounded-lg border p-3 transition-colors"
                :class="registerWriteMode === 'append' ? 'border-primary/40 bg-primary/5' : 'border-border/70'"
              >
                <input v-model="registerWriteMode" type="radio" value="append" class="mr-1.5 align-middle">
                <span class="text-xs font-semibold text-foreground">기존 클립에 추가</span>
                <p class="mt-1 text-[11px] text-muted-foreground">중복 음원은 자동으로 제외합니다.</p>
              </label>
              <label
                class="cursor-pointer rounded-lg border p-3 transition-colors"
                :class="registerWriteMode === 'replace' ? 'border-warning bg-warning-soft' : 'border-border/70'"
              >
                <input v-model="registerWriteMode" type="radio" value="replace" class="mr-1.5 align-middle">
                <span class="text-xs font-semibold text-foreground">클립 전체 교체</span>
                <p class="mt-1 text-[11px] text-muted-foreground">key·이름·태그·메모는 유지합니다.</p>
              </label>
            </div>
          </div>

          <div v-else class="mt-4 space-y-3">
            <label class="block space-y-1.5">
              <span class="text-[11px] font-bold uppercase tracking-wide text-muted-foreground">voice key</span>
              <input
                ref="registerKeyInputEl"
                v-model="registerKey"
                type="text"
                spellcheck="false"
                class="h-10 w-full rounded-md border border-input bg-background px-3 font-mono text-sm outline-none focus:border-primary"
                placeholder="ba_asuna"
                @keyup.enter="confirmRegister"
              >
              <span class="text-[11px] text-muted-foreground">캐릭터에 배정되는 영구 식별자. 영문·숫자·밑줄 권장.</span>
              <span v-if="registerKeyConflict" class="block text-[11px] font-semibold text-warning">
                이미 존재하는 key입니다. “기존 음성에 반영”에서 {{ registerKeyConflict.display_name }}을 선택하세요.
              </span>
            </label>

            <label class="block space-y-1.5">
              <span class="text-[11px] font-bold uppercase tracking-wide text-muted-foreground">표시 이름</span>
              <input
                v-model="registerName"
                type="text"
                class="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary"
                placeholder="아스나"
                @keyup.enter="confirmRegister"
              >
            </label>
          </div>

          <div class="mt-5 flex justify-end gap-2">
            <button
              type="button"
              class="inline-flex h-10 items-center justify-center rounded-md border border-border/70 bg-card px-4 text-sm font-semibold hover:bg-muted"
              @click="registerOpen = false"
            >
              취소
            </button>
            <button
              type="button"
              class="inline-flex h-10 items-center gap-2 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="!canConfirmRegister"
              @click="confirmRegister"
            >
              <LoaderCircle v-if="importingVoice" :size="15" class="animate-spin" />
              <Plus v-else :size="15" />
              {{ registerTargetMode === "existing" ? (registerWriteMode === "replace" ? "클립 전체 교체" : "기존 음성에 추가") : "새 음성 등록" }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Add-from-library modal ── -->
    <Teleport to="body">
      <div
        v-if="libraryOpen"
        class="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-6"
        @click.self="libraryOpen = false"
      >
        <div class="flex max-h-[80vh] w-full max-w-lg flex-col overflow-hidden rounded-lg border border-border/70 bg-card shadow-xl">
          <div class="flex shrink-0 items-center justify-between gap-3 border-b border-border/70 px-5 py-4">
            <div>
              <h3 class="text-base font-bold text-foreground">라이브러리에서 추가</h3>
              <p class="mt-1 text-xs text-muted-foreground">음성을 골라 레퍼런스 묶음에 추가합니다.</p>
            </div>
            <button
              type="button"
              class="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
              @click="libraryOpen = false"
            >
              <X :size="16" />
            </button>
          </div>

          <div class="shrink-0 border-b border-border/70 p-3">
            <label class="relative block">
              <Search :size="15" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
              <input
                v-model="librarySearch"
                type="search"
                class="h-9 w-full rounded-md border border-input bg-background pl-9 pr-3 text-sm outline-none focus:border-primary"
                placeholder="이름 · voice key · 태그 검색"
              >
            </label>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto p-3">
            <div
              v-if="libraryLoading"
              class="flex items-center justify-center gap-2 p-6 text-sm text-muted-foreground"
            >
              <LoaderCircle :size="15" class="animate-spin" /> 불러오는 중…
            </div>
            <div
              v-else-if="filteredLibraryVoices.length === 0"
              class="rounded-md border border-dashed border-border p-4 text-sm text-muted-foreground"
            >
              표시할 음성이 없습니다.
            </div>
            <div v-else class="space-y-1.5">
              <div
                v-for="voice in filteredLibraryVoices"
                :key="voice.id"
                class="flex items-center gap-2.5 rounded-lg border px-3 py-2 transition-colors"
                :class="isLibrarySelected(voice.id) ? 'border-primary/40 bg-primary/5' : 'border-border/70'"
              >
                <input
                  type="checkbox"
                  class="size-4 shrink-0"
                  :checked="isLibrarySelected(voice.id)"
                  @change="setLibrarySelected(voice.id, ($event.target as HTMLInputElement).checked)"
                >
                <button
                  type="button"
                  class="grid size-8 shrink-0 place-items-center rounded-md transition-colors"
                  :class="playingAudioKey === `lib:${voice.id}` ? 'bg-primary text-primary-foreground' : 'bg-primary/10 text-primary hover:bg-primary/20'"
                  title="미리 듣기"
                  @click="toggleLibraryPreview(voice.id)"
                >
                  <Pause v-if="playingAudioKey === `lib:${voice.id}`" :size="13" />
                  <Play v-else :size="13" />
                </button>
                <label class="min-w-0 flex-1 cursor-pointer" @click="setLibrarySelected(voice.id, !isLibrarySelected(voice.id))">
                  <p class="truncate text-sm font-semibold text-foreground">{{ voice.display_name }}</p>
                  <div class="mt-0.5 flex flex-wrap gap-1">
                    <span v-if="voice.work" class="rounded bg-primary/10 px-1.5 py-0.5 text-[11px] font-medium text-primary">작품 · {{ voice.work }}</span>
                    <span class="rounded bg-info-soft px-1.5 py-0.5 text-[11px] font-medium text-info">성별 · {{ genderLabel(voice.gender) }}</span>
                    <span
                      v-for="tag in voice.tags"
                      :key="tag"
                      class="rounded bg-primary/8 px-1.5 py-0.5 text-[11px] font-medium text-primary"
                    >
                      {{ tag }}
                    </span>
                  </div>
                </label>
              </div>
            </div>
          </div>

          <div class="flex shrink-0 items-center justify-between gap-3 border-t border-border/70 p-3">
            <span class="text-xs text-muted-foreground">{{ librarySelectedIds.size }}개 선택</span>
            <div class="flex gap-2">
              <button
                type="button"
                class="inline-flex h-10 items-center justify-center rounded-md border border-border/70 bg-card px-4 text-sm font-semibold hover:bg-muted"
                @click="libraryOpen = false"
              >
                취소
              </button>
              <button
                type="button"
                class="inline-flex h-10 items-center gap-2 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
                :disabled="addingLibrary || librarySelectedIds.size === 0"
                @click="confirmAddLibrary"
              >
                <LoaderCircle v-if="addingLibrary" :size="15" class="animate-spin" />
                <Plus v-else :size="15" />
                추가
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
