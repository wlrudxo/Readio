<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import {
  AudioLines,
  ChevronDown,
  ChevronUp,
  Copy,
  FileAudio,
  FolderOpen,
  LoaderCircle,
  Pause,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Save,
  Search,
  Tags,
  Trash2,
  Upload,
  X,
} from "lucide-vue-next";
import VoiceSourceTestTab from "../components/voice-library/VoiceSourceTestTab.vue";
import { apiUrl, fetchJson } from "../lib/api";
import { invokeElectron } from "../lib/electronBridge";
import { useConfirmStore } from "../store/confirmStore";
import { useToastStore } from "../store/toastStore";

type VoiceClip = {
  clip_uid: string;
  path: string;
  original_filename: string;
  source_relative_path: string;
  content_sha256: string;
  duration_ms: number | null;
  order: number;
  enabled: boolean;
  style_tags?: string[];
  file_exists: boolean;
  error?: string | null;
};

type VoiceAsset = {
  id: string;
  voice_key: string;
  ref_audio: string;
  display_name: string;
  label: string;
  notes: string;
  work: string;
  gender: "female" | "male" | "other" | "unknown";
  tags: string[];
  enabled: boolean;
  asset_revision: number;
  asset_fingerprint: string;
  clip_count: number;
  active_clip_count: number;
  total_duration_sec: number;
  effective_duration_sec: number;
  target_duration_sec: number;
  readiness: "ready_120s" | "ready_short" | "error" | "empty" | "disabled";
  ready: boolean;
  errors: Array<{ clip_uid: string; reason: string }>;
  clips?: VoiceClip[];
  created_at?: string | null;
  updated_at?: string | null;
};

type VoiceUsage = {
  book_id: string;
  speaker_key: string;
  name: string;
};

type VoiceLibraryTab = "library" | "test";
const route = useRoute();
const confirmStore = useConfirmStore();
const toastStore = useToastStore();

const voices = ref<VoiceAsset[]>([]);
const selectedVoiceId = ref("");
const selectedDetail = ref<VoiceAsset | null>(null);
const loading = ref(false);
const detailLoading = ref(false);
const saving = ref(false);
const searchQuery = ref("");
const selectedWork = ref("");
const selectedGender = ref("");
const selectedTag = ref("");
const tagFilterOpen = ref(false);
const metadataOpen = ref(false);
const tagFilterRoot = ref<HTMLElement | null>(null);
const filterMode = ref<"all" | "ready" | "short" | "error" | "disabled">("all");
const activeAudio = ref<HTMLAudioElement | null>(null);
const playingKey = ref("");

const editForm = ref({ displayName: "", notes: "", work: "", gender: "unknown", tagsText: "", enabled: true });

const currentTab = computed<VoiceLibraryTab>(() => {
  const value = typeof route.query.tab === "string" ? route.query.tab as VoiceLibraryTab : "library";
  return value === "test" ? "test" : "library";
});
const pageTitle = computed(() => currentTab.value === "test" ? "음성함 - 음성 제작" : "음성함 - 라이브러리");

const selectedSummary = computed(() => voices.value.find((voice) => voice.voice_key === selectedVoiceId.value) ?? null);
const availableWorks = computed(() => {
  const counts = new Map<string, { label: string; count: number }>();
  for (const voice of voices.value) {
    const label = voice.work?.trim();
    const key = label?.toLocaleLowerCase();
    if (!label || !key) continue;
    const current = counts.get(key);
    counts.set(key, { label: current?.label ?? label, count: (current?.count ?? 0) + 1 });
  }
  return [...counts.entries()]
    .map(([key, value]) => ({ key, ...value }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
});
const availableGenders = computed(() => {
  const counts = new Map<string, number>();
  for (const voice of voices.value) counts.set(voice.gender, (counts.get(voice.gender) ?? 0) + 1);
  return ["female", "male", "other", "unknown"]
    .filter((gender) => counts.has(gender))
    .map((gender) => ({ key: gender, label: genderLabel(gender), count: counts.get(gender) ?? 0 }));
});
const availableTags = computed(() => {
  const counts = new Map<string, { label: string; count: number }>();
  for (const voice of voices.value) {
    for (const rawTag of voice.tags ?? []) {
      const label = rawTag.trim();
      const key = label.toLocaleLowerCase();
      if (!key) continue;
      const current = counts.get(key);
      counts.set(key, { label: current?.label ?? label, count: (current?.count ?? 0) + 1 });
    }
  }
  return [...counts.entries()]
    .map(([key, value]) => ({ key, ...value }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
});
const selectedWorkLabel = computed(() => availableWorks.value.find((work) => work.key === selectedWork.value)?.label ?? selectedWork.value);
const selectedTagLabel = computed(() => availableTags.value.find((tag) => tag.key === selectedTag.value)?.label ?? selectedTag.value);
const activeClassificationFilterCount = computed(() => [selectedWork.value, selectedGender.value, selectedTag.value].filter(Boolean).length);
const filteredVoices = computed(() => {
  const query = searchQuery.value.trim().toLocaleLowerCase();
  return voices.value.filter((voice) => {
    if (filterMode.value === "ready" && voice.readiness !== "ready_120s") return false;
    if (filterMode.value === "short" && voice.readiness !== "ready_short") return false;
    if (filterMode.value === "error" && !["error", "empty"].includes(voice.readiness)) return false;
    if (filterMode.value === "disabled" && voice.readiness !== "disabled") return false;
    if (selectedWork.value && voice.work.toLocaleLowerCase() !== selectedWork.value) return false;
    if (selectedGender.value && voice.gender !== selectedGender.value) return false;
    if (selectedTag.value && !(voice.tags ?? []).some((tag) => tag.toLocaleLowerCase() === selectedTag.value)) return false;
    if (!query) return true;
    return [voice.display_name, voice.voice_key, voice.notes, voice.work, genderLabel(voice.gender), ...(voice.tags ?? [])]
      .join(" ")
      .toLocaleLowerCase()
      .includes(query);
  });
});

const orderedClips = computed(() => {
  const clips = [...(selectedDetail.value?.clips ?? [])].sort((a, b) => a.order - b.order);
  let remainingMs = Math.round((selectedDetail.value?.target_duration_sec ?? 120) * 1000);
  return clips.map((clip) => {
    const durationMs = clip.enabled ? Math.max(0, clip.duration_ms ?? 0) : 0;
    const usedMs = Math.min(remainingMs, durationMs);
    remainingMs -= usedMs;
    return {
      ...clip,
      usedMs,
      usage: !clip.enabled ? "제외" : usedMs <= 0 ? "120초 밖" : usedMs < durationMs ? "일부 사용" : "전체 사용",
    };
  });
});

function parseTags(raw: string) {
  const seen = new Set<string>();
  return raw.split(/[,;\n]+/).map((tag) => tag.trim()).filter((tag) => {
    const key = tag.toLocaleLowerCase();
    if (!tag || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function genderLabel(gender: string) {
  if (gender === "female") return "여성";
  if (gender === "male") return "남성";
  if (gender === "other") return "기타";
  return "미지정";
}

function formatDuration(seconds: number | null | undefined) {
  return `${Number(seconds ?? 0).toFixed(1)}초`;
}

function formatClipDuration(durationMs: number | null) {
  return durationMs == null ? "-" : `${(durationMs / 1000).toFixed(2)}초`;
}

function shortHash(value: string | null | undefined) {
  return value ? value.slice(0, 12) : "-";
}

function readinessClass(voice: VoiceAsset) {
  if (voice.readiness === "ready_120s") return "bg-success-soft text-success";
  if (voice.readiness === "ready_short") return "bg-warning-soft text-warning";
  if (voice.readiness === "disabled") return "bg-muted text-muted-foreground";
  return "bg-destructive/15 text-destructive";
}

function voiceSummary(voice: VoiceAsset) {
  return [voice.work, voice.gender === "unknown" ? "" : genderLabel(voice.gender), ...(voice.tags ?? [])].filter(Boolean).join(" · ");
}

function compactReadinessLabel(voice: VoiceAsset) {
  if (voice.readiness === "ready_120s") return "● 120s";
  if (voice.readiness === "ready_short") return `◐ ${voice.effective_duration_sec.toFixed(1)}s`;
  if (voice.readiness === "disabled") return "숨김";
  if (voice.readiness === "empty") return "클립 없음";
  return "오류";
}

function clipSecondaryLabel(clip: VoiceClip) {
  const source = String(clip.source_relative_path || clip.path || "").replace(/\\/g, "/");
  if (!source) return "";
  const basename = source.split("/").pop() ?? source;
  return basename === clip.original_filename ? "" : source;
}

function selectTag(tagKey: string) {
  selectedTag.value = tagKey;
}

function clearClassificationFilters() {
  selectedWork.value = "";
  selectedGender.value = "";
  selectedTag.value = "";
}

function handleDocumentPointerDown(event: PointerEvent) {
  if (!tagFilterOpen.value || tagFilterRoot.value?.contains(event.target as Node)) return;
  tagFilterOpen.value = false;
}

function stopAudio() {
  activeAudio.value?.pause();
  activeAudio.value = null;
  playingKey.value = "";
}

function toggleClipAudio(voiceKey: string, clip: VoiceClip) {
  const key = `${voiceKey}:${clip.clip_uid}`;
  if (playingKey.value === key) {
    stopAudio();
    return;
  }
  stopAudio();
  const audio = new Audio(apiUrl(`/voices/library/${encodeURIComponent(voiceKey)}/clips/${encodeURIComponent(clip.clip_uid)}/audio`));
  activeAudio.value = audio;
  playingKey.value = key;
  audio.addEventListener("ended", stopAudio, { once: true });
  audio.addEventListener("error", stopAudio, { once: true });
  void audio.play().catch(() => {
    stopAudio();
    toastStore.pushToast({ type: "error", message: "클립을 재생하지 못했습니다.", durationMs: 2500 });
  });
}

async function loadVoices() {
  loading.value = true;
  try {
    const payload = await fetchJson<{ items: VoiceAsset[] }>("/voices/library", undefined, "음성함을 불러오지 못했습니다.");
    voices.value = payload.items ?? [];
    if (selectedVoiceId.value && !voices.value.some((voice) => voice.voice_key === selectedVoiceId.value)) {
      selectedVoiceId.value = "";
    }
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "음성함을 불러오지 못했습니다.", durationMs: 4000 });
  } finally {
    loading.value = false;
  }
}

async function loadVoiceDetail(voiceKey: string) {
  if (!voiceKey) {
    selectedDetail.value = null;
    return;
  }
  detailLoading.value = true;
  try {
    const payload = await fetchJson<{ item: VoiceAsset }>(
      `/voices/library/${encodeURIComponent(voiceKey)}`,
      undefined,
      "음성 상세 정보를 불러오지 못했습니다.",
    );
    selectedDetail.value = payload.item;
    editForm.value = {
      displayName: payload.item.display_name,
      notes: payload.item.notes ?? "",
      work: payload.item.work ?? "",
      gender: payload.item.gender ?? "unknown",
      tagsText: (payload.item.tags ?? []).join(", "),
      enabled: payload.item.enabled,
    };
  } catch (error) {
    selectedDetail.value = null;
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "음성 상세 정보를 불러오지 못했습니다.", durationMs: 4000 });
  } finally {
    detailLoading.value = false;
  }
}

function applyMutation(payload: { item?: VoiceAsset; items?: VoiceAsset[] }) {
  if (payload.items) voices.value = payload.items;
  if (payload.item) {
    selectedDetail.value = payload.item;
    selectedVoiceId.value = payload.item.voice_key;
  }
}

async function saveMetadata() {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  saving.value = true;
  try {
    const payload = await fetchJson<{ item: VoiceAsset; items: VoiceAsset[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          display_name: editForm.value.displayName.trim() || voice.voice_key,
          notes: editForm.value.notes,
          work: editForm.value.work.trim(),
          gender: editForm.value.gender,
          tags: parseTags(editForm.value.tagsText),
          enabled: editForm.value.enabled,
        }),
      },
      "음성 정보를 저장하지 못했습니다.",
    );
    applyMutation(payload);
    metadataOpen.value = false;
    toastStore.pushToast({ type: "success", message: "음성 정보를 저장했습니다.", durationMs: 1800 });
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "음성 정보를 저장하지 못했습니다.", durationMs: 3500 });
  } finally {
    saving.value = false;
  }
}

async function copyVoiceKey(voice: VoiceAsset) {
  try {
    await navigator.clipboard.writeText(voice.ref_audio);
    toastStore.pushToast({ type: "success", message: `${voice.ref_audio} 복사됨`, durationMs: 1600 });
  } catch {
    toastStore.pushToast({ type: "error", message: "voice key 복사에 실패했습니다.", durationMs: 2200 });
  }
}

async function importIntoSelected(kind: "files" | "folder", replace: boolean) {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  const source = kind === "files"
    ? await invokeElectron<string[] | null>("dialog:pick-audio-files")
    : await invokeElectron<string | null>("dialog:pick-folder");
  if (!source || (Array.isArray(source) && !source.length)) return;
  if (replace) {
    const confirmed = await confirmStore.openConfirm({
      title: "레퍼런스 세트 전체 교체",
      message: `${voice.display_name}의 현재 ${voice.clip_count}개 클립을 선택한 폴더로 교체합니다.`,
      details: ["새 파일의 복사·검증이 모두 성공한 뒤 기존 세트를 정리합니다.", "voice key는 유지되며 기존 생성 음성은 재생성 필요 상태가 됩니다."],
      confirmText: "전체 교체",
      cancelText: "취소",
      tone: "danger",
    });
    if (!confirmed) return;
  }
  saving.value = true;
  try {
    const endpoint = kind === "files" ? "/voices/library/import-files" : "/voices/library/import-folder";
    const sourceBody = kind === "files" ? { file_paths: source } : { source_dir: source };
    const payload = await fetchJson<{ item: VoiceAsset; items: VoiceAsset[]; imported: VoiceClip[]; skipped: unknown[] }>(
      endpoint,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...sourceBody, voice_key: voice.voice_key, replace }),
      },
      replace ? "레퍼런스 세트를 교체하지 못했습니다." : "클립을 추가하지 못했습니다.",
    );
    applyMutation(payload);
    toastStore.pushToast({ type: "success", message: `${payload.imported.length}개 클립을 ${replace ? "교체" : "추가"}했습니다.`, durationMs: 2500 });
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "클립 변경에 실패했습니다.", durationMs: 4000 });
  } finally {
    saving.value = false;
  }
}

async function patchClip(clip: VoiceClip, patch: Record<string, unknown>) {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  saving.value = true;
  try {
    const payload = await fetchJson<{ item: VoiceAsset; items: VoiceAsset[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}/clips/${encodeURIComponent(clip.clip_uid)}`,
      { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) },
      "클립을 수정하지 못했습니다.",
    );
    applyMutation(payload);
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "클립을 수정하지 못했습니다.", durationMs: 3500 });
  } finally {
    saving.value = false;
  }
}

async function moveClip(clipUid: string, offset: number) {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  const ids = orderedClips.value.map((clip) => clip.clip_uid);
  const index = ids.indexOf(clipUid);
  const nextIndex = index + offset;
  if (index < 0 || nextIndex < 0 || nextIndex >= ids.length) return;
  [ids[index], ids[nextIndex]] = [ids[nextIndex], ids[index]];
  saving.value = true;
  try {
    const payload = await fetchJson<{ item: VoiceAsset; items: VoiceAsset[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}/clips/order`,
      { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clip_uids: ids }) },
      "클립 순서를 저장하지 못했습니다.",
    );
    applyMutation(payload);
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "클립 순서를 저장하지 못했습니다.", durationMs: 3500 });
  } finally {
    saving.value = false;
  }
}

async function deleteClip(clip: VoiceClip) {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  const confirmed = await confirmStore.openConfirm({
    title: "레퍼런스 클립 삭제",
    message: clip.original_filename,
    details: ["이 음성을 사용한 기존 합성 결과는 재생성 필요 상태가 됩니다."],
    confirmText: "삭제",
    cancelText: "취소",
    tone: "danger",
  });
  if (!confirmed) return;
  stopAudio();
  saving.value = true;
  try {
    const payload = await fetchJson<{ item: VoiceAsset; items: VoiceAsset[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}/clips/${encodeURIComponent(clip.clip_uid)}`,
      { method: "DELETE" },
      "클립을 삭제하지 못했습니다.",
    );
    applyMutation(payload);
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "클립을 삭제하지 못했습니다.", durationMs: 3500 });
  } finally {
    saving.value = false;
  }
}

async function deleteVoice() {
  const voice = selectedDetail.value;
  if (!voice || saving.value) return;
  saving.value = true;
  try {
    const usagePayload = await fetchJson<{ items: VoiceUsage[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}/usages`,
      undefined,
      "음성 사용처를 확인하지 못했습니다.",
    );
    const usages = usagePayload.items;
    const details = usages.length > 0
      ? [
          "아래 프로젝트의 현재 캐릭터 배정만 해제합니다.",
          ...usages.map((usage) => {
            const speakerLabel = usage.name || usage.speaker_key;
            const speakerKey = usage.speaker_key && usage.speaker_key !== speakerLabel ? ` (${usage.speaker_key})` : "";
            return `${usage.book_id} · ${speakerLabel}${speakerKey}`;
          }),
          "기존에 생성된 음성과 타임라인은 유지됩니다.",
          "다시 생성하려면 해당 캐릭터에 새 음성을 배정해야 합니다.",
        ]
      : ["음성 키와 포함된 모든 레퍼런스 클립이 삭제됩니다."];
    const confirmed = await confirmStore.openConfirm({
      title: usages.length > 0 ? "배정 해제 후 음성 삭제" : "라이브러리 음성 삭제",
      message: `${voice.display_name} · ${voice.clip_count}개 클립`,
      details,
      confirmText: usages.length > 0 ? "배정 해제 후 삭제" : "삭제",
      cancelText: "취소",
      tone: "danger",
    });
    if (!confirmed) return;

    stopAudio();
    const detachQuery = usages.length > 0 ? "?detach_project_casts=true" : "";
    const payload = await fetchJson<{ items: VoiceAsset[]; detached_usages: VoiceUsage[] }>(
      `/voices/library/${encodeURIComponent(voice.voice_key)}${detachQuery}`,
      { method: "DELETE" },
      "라이브러리 음성을 삭제하지 못했습니다.",
    );
    voices.value = payload.items;
    selectedVoiceId.value = "";
    selectedDetail.value = null;
    if (payload.detached_usages.length > 0) {
      toastStore.pushToast({
        type: "success",
        message: `프로젝트 캐릭터 ${payload.detached_usages.length}개의 배정을 해제하고 음성을 삭제했습니다.`,
        durationMs: 3500,
      });
    }
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "라이브러리 음성을 삭제하지 못했습니다.", durationMs: 3500 });
  } finally {
    saving.value = false;
  }
}

async function handleVoiceImported(voiceId: string) {
  await loadVoices();
  if (voiceId) selectedVoiceId.value = voiceId;
}

watch(selectedVoiceId, (voiceKey) => {
  metadataOpen.value = false;
  void loadVoiceDetail(voiceKey);
});
onMounted(() => {
  document.addEventListener("pointerdown", handleDocumentPointerDown);
  void loadVoices();
});
onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", handleDocumentPointerDown);
  stopAudio();
});
</script>

<template>
  <main class="flex h-full min-h-0 flex-col">
    <div class="flex shrink-0 flex-wrap items-center justify-between gap-3">
      <h1 class="text-2xl font-semibold tracking-tight text-foreground">{{ pageTitle }}</h1>
      <button
        v-if="currentTab === 'library'"
        type="button"
        class="grid size-9 place-items-center rounded-md border border-border bg-background hover:bg-muted"
        title="새로고침"
        @click="loadVoices"
      >
        <RefreshCw :size="15" :class="{ 'animate-spin': loading }" />
      </button>
    </div>

    <VoiceSourceTestTab v-if="currentTab === 'test'" class="min-h-0 flex-1" @voice-imported="handleVoiceImported" />

    <section v-else class="mt-4 grid min-h-0 flex-1 grid-cols-[minmax(20rem,0.9fr)_minmax(32rem,1.3fr)] gap-4">
      <div class="flex min-h-0 flex-col rounded-xl border border-border/70 bg-card shadow-sm">
        <div class="space-y-2.5 border-b border-border/70 p-3">
          <div ref="tagFilterRoot" class="relative flex items-center gap-2">
            <label class="relative min-w-0 flex-1">
              <Search :size="15" class="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
              <input v-model="searchQuery" type="search" class="h-10 w-full rounded-md border border-input bg-background pl-9 pr-3 text-sm" placeholder="이름 · 작품 · 성별 · 태그 · 메모" >
            </label>
            <button
              type="button"
              class="inline-flex h-10 shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-3 text-xs font-semibold hover:bg-muted"
              :class="activeClassificationFilterCount ? 'border-primary/40 text-primary' : 'text-muted-foreground'"
              @click="tagFilterOpen = !tagFilterOpen"
            >
              <Tags :size="14" /> 분류 필터
              <span v-if="activeClassificationFilterCount" class="rounded-full bg-primary px-1.5 py-0.5 text-[10px] text-primary-foreground">{{ activeClassificationFilterCount }}</span>
            </button>
            <div v-if="tagFilterOpen" class="absolute right-0 top-12 z-30 w-96 space-y-3 rounded-lg border border-border bg-card p-3 shadow-xl">
              <div class="mb-2 flex items-center justify-between gap-2">
                <p class="text-xs font-bold text-foreground">작품 · 성별 · 태그로 좁히기</p>
                <button v-if="activeClassificationFilterCount" type="button" class="text-[11px] font-semibold text-primary hover:underline" @click="clearClassificationFilters">전체 보기</button>
              </div>
              <div>
                <p class="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-muted-foreground">작품</p>
                <div class="flex flex-wrap gap-1.5">
                  <button v-for="work in availableWorks" :key="work.key" type="button" class="rounded-full border px-2 py-1 text-[11px] font-semibold transition-colors" :class="selectedWork === work.key ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-muted-foreground hover:border-primary/40 hover:text-foreground'" @click="selectedWork = selectedWork === work.key ? '' : work.key">
                    {{ work.label }} <span class="opacity-70">{{ work.count }}</span>
                  </button>
                </div>
              </div>
              <div>
                <p class="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-muted-foreground">성별</p>
                <div class="flex flex-wrap gap-1.5">
                  <button v-for="gender in availableGenders" :key="gender.key" type="button" class="rounded-full border px-2 py-1 text-[11px] font-semibold transition-colors" :class="selectedGender === gender.key ? 'border-info bg-info text-info-foreground' : 'border-border text-muted-foreground hover:border-info/40 hover:text-foreground'" @click="selectedGender = selectedGender === gender.key ? '' : gender.key">
                    {{ gender.label }} <span class="opacity-70">{{ gender.count }}</span>
                  </button>
                </div>
              </div>
              <div>
                <p class="mb-1.5 text-[10px] font-bold uppercase tracking-wide text-muted-foreground">태그</p>
                <div class="flex max-h-44 flex-wrap gap-1.5 overflow-y-auto pr-1">
                  <button v-for="tag in availableTags" :key="tag.key" type="button" class="rounded-full border px-2 py-1 text-[11px] font-semibold transition-colors" :class="selectedTag === tag.key ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-muted-foreground hover:border-primary/40 hover:text-foreground'" @click="selectTag(selectedTag === tag.key ? '' : tag.key)">
                    {{ tag.label }} <span class="opacity-70">{{ tag.count }}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="option in [
                { value: 'all', label: '전체' },
                { value: 'ready', label: '120초 완료' },
                { value: 'short', label: '120초 미만' },
                { value: 'error', label: '오류' },
                { value: 'disabled', label: '비활성' },
              ]"
              :key="option.value"
              type="button"
              class="rounded-full border px-2.5 py-1 text-xs font-semibold"
              :class="filterMode === option.value ? 'border-primary bg-primary text-primary-foreground' : 'border-border text-muted-foreground hover:bg-muted'"
              @click="filterMode = option.value as typeof filterMode"
            >
              {{ option.label }}
            </button>
          </div>
          <div v-if="activeClassificationFilterCount" class="flex flex-wrap items-center gap-1.5">
            <span class="text-[11px] font-semibold text-muted-foreground">선택 분류</span>
            <button v-if="selectedWork" type="button" class="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-1 text-[11px] font-semibold text-primary hover:bg-primary/15" @click="selectedWork = ''">
              작품 · {{ selectedWorkLabel }} <X :size="12" />
            </button>
            <button v-if="selectedGender" type="button" class="inline-flex items-center gap-1 rounded-full bg-info-soft px-2 py-1 text-[11px] font-semibold text-info hover:bg-info/15" @click="selectedGender = ''">
              성별 · {{ genderLabel(selectedGender) }} <X :size="12" />
            </button>
            <button v-if="selectedTag" type="button" class="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-1 text-[11px] font-semibold text-primary hover:bg-primary/15" @click="selectTag('')">
              {{ selectedTagLabel }} <X :size="12" />
            </button>
          </div>
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto">
          <div v-if="loading && !voices.length" class="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <LoaderCircle :size="17" class="animate-spin" /> 불러오는 중
          </div>
          <div v-else-if="!filteredVoices.length" class="grid h-full place-items-center p-8 text-center text-sm text-muted-foreground">
            <div><FileAudio :size="34" class="mx-auto mb-3 text-primary/70" />표시할 음성이 없습니다.</div>
          </div>
          <button
            v-for="voice in filteredVoices"
            v-else
            :key="voice.voice_key"
            type="button"
            class="flex w-full items-center gap-3 border-b border-border/50 px-4 py-2 text-left transition hover:bg-muted/50"
            :class="selectedVoiceId === voice.voice_key ? 'bg-primary/5 shadow-[inset_3px_0_0_var(--color-primary)]' : ''"
            @click="selectedVoiceId = voice.voice_key"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm font-semibold text-foreground">{{ voice.display_name }}</span>
              <span class="block truncate text-[11px] text-muted-foreground" :title="voiceSummary(voice)">{{ voiceSummary(voice) }}</span>
            </span>
            <span class="shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums" :class="readinessClass(voice)">{{ compactReadinessLabel(voice) }}</span>
          </button>
        </div>
      </div>

      <div class="min-h-0 overflow-hidden rounded-xl border border-border/70 bg-card shadow-sm">
        <div v-if="!selectedSummary" class="grid h-full place-items-center p-10 text-center text-muted-foreground">
          <div><AudioLines :size="42" class="mx-auto mb-4 text-primary/60" /><p class="font-semibold">왼쪽에서 음성을 선택하세요.</p></div>
        </div>
        <div v-else-if="detailLoading || !selectedDetail" class="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
          <LoaderCircle :size="17" class="animate-spin" /> 상세 정보 로딩 중
        </div>
        <div v-else class="flex h-full min-h-0 flex-col">
          <div class="shrink-0 border-b border-border/70 p-4">
            <div class="flex items-start justify-between gap-4">
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <h2 class="truncate text-lg font-bold">{{ selectedDetail.display_name }}</h2>
                  <span class="rounded-full px-2 py-1 text-[10px] font-bold tabular-nums" :class="readinessClass(selectedDetail)">{{ compactReadinessLabel(selectedDetail) }}</span>
                </div>
                <button type="button" class="mt-1 inline-flex items-center gap-1.5 font-mono text-xs text-muted-foreground hover:text-foreground" @click="copyVoiceKey(selectedDetail)">
                  {{ selectedDetail.ref_audio }} <Copy :size="12" />
                </button>
                <div class="mt-2 flex flex-wrap gap-1">
                  <span v-if="selectedDetail.work" class="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">작품 · {{ selectedDetail.work }}</span>
                  <span class="rounded bg-info-soft px-1.5 py-0.5 text-[10px] font-semibold text-info">성별 · {{ genderLabel(selectedDetail.gender) }}</span>
                  <span v-for="tag in selectedDetail.tags" :key="tag" class="rounded bg-primary/8 px-1.5 py-0.5 text-[10px] font-semibold text-primary">{{ tag }}</span>
                </div>
              </div>
              <div class="flex flex-wrap items-center justify-end gap-2">
                <button type="button" class="inline-flex h-9 items-center gap-2 rounded-md border border-border px-3 text-xs font-bold hover:bg-muted" :class="metadataOpen ? 'bg-muted text-foreground' : ''" @click="metadataOpen = !metadataOpen"><Pencil :size="14" /> 정보 편집</button>
                <button type="button" class="inline-flex h-9 items-center gap-2 rounded-md border border-border px-3 text-xs font-bold hover:bg-muted" :disabled="saving" @click="importIntoSelected('folder', false)"><FolderOpen :size="14" /> 폴더 추가</button>
                <button type="button" class="inline-flex h-9 items-center gap-2 rounded-md bg-primary px-3 text-xs font-bold text-primary-foreground" :disabled="saving" @click="importIntoSelected('files', false)"><Plus :size="14" /> 클립 추가</button>
              </div>
            </div>
            <div class="mt-3 flex items-center justify-between gap-4 text-xs">
              <p class="font-semibold text-foreground" :title="`rev ${selectedDetail.asset_revision} · ${shortHash(selectedDetail.asset_fingerprint)}`">
                {{ selectedDetail.active_clip_count }}/{{ selectedDetail.clip_count }} 활성
                <span class="mx-1 text-muted-foreground">·</span>
                <span class="text-muted-foreground">원본 {{ formatDuration(selectedDetail.total_duration_sec) }}</span>
                <span class="mx-1 text-muted-foreground">·</span>
                유효 {{ formatDuration(selectedDetail.effective_duration_sec) }} / 120초
              </p>
            </div>

            <div v-if="metadataOpen" class="mt-4 rounded-lg border border-border/70 bg-muted/20 p-3">
              <div class="grid gap-3 xl:grid-cols-[minmax(11rem,0.8fr)_minmax(10rem,0.8fr)_minmax(8rem,0.55fr)_minmax(14rem,1fr)_minmax(16rem,1.2fr)]">
                <label class="block space-y-1.5"><span class="text-[11px] font-bold text-muted-foreground">표시 이름</span><input v-model="editForm.displayName" class="h-9 w-full rounded-md border border-input bg-card px-3 text-sm" ></label>
                <label class="block space-y-1.5"><span class="text-[11px] font-bold text-muted-foreground">작품</span><input v-model="editForm.work" class="h-9 w-full rounded-md border border-input bg-card px-3 text-sm" placeholder="예: 원신" ></label>
                <label class="block space-y-1.5"><span class="text-[11px] font-bold text-muted-foreground">성별</span><select v-model="editForm.gender" class="h-9 w-full rounded-md border border-input bg-card px-3 text-sm"><option value="female">여성</option><option value="male">남성</option><option value="other">기타</option><option value="unknown">미지정</option></select></label>
                <label class="block space-y-1.5"><span class="text-[11px] font-bold text-muted-foreground">태그</span><textarea v-model="editForm.tagsText" rows="1" class="min-h-9 w-full resize-none overflow-hidden rounded-md border border-input bg-card px-3 py-2 text-sm leading-5 [field-sizing:content]" placeholder="쉼표로 구분" /></label>
                <label class="block space-y-1.5"><span class="text-[11px] font-bold text-muted-foreground">메모</span><textarea v-model="editForm.notes" rows="2" class="min-h-9 w-full resize-y rounded-md border border-input bg-card px-3 py-2 text-sm" /></label>
              </div>
              <div class="mt-3 flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
                <label class="mr-auto inline-flex h-9 items-center gap-2 rounded-md border border-border bg-card px-3 text-xs font-semibold"><input v-model="editForm.enabled" type="checkbox" class="size-4" ><span>음성 활성화</span></label>
                <button type="button" class="inline-flex h-9 items-center justify-center gap-2 rounded-md border border-warning/30 bg-card px-3 text-xs font-bold text-warning hover:bg-warning-soft" :disabled="saving" @click="importIntoSelected('folder', true)"><Upload :size="14" /> 폴더로 전체 교체</button>
                <button type="button" class="inline-flex h-9 items-center justify-center gap-2 rounded-md border border-destructive/30 bg-card px-3 text-xs font-bold text-destructive hover:bg-destructive-soft" :disabled="saving" @click="deleteVoice"><Trash2 :size="14" /> 음성 및 클립 삭제</button>
                <button type="button" class="inline-flex h-9 items-center justify-center gap-2 rounded-md bg-foreground px-4 text-xs font-bold text-background disabled:opacity-50" :disabled="saving" @click="saveMetadata"><LoaderCircle v-if="saving" :size="14" class="animate-spin" /><Save v-else :size="14" /> 정보 저장</button>
              </div>
            </div>

            <div v-if="selectedDetail.errors.length" class="mt-3 rounded-md border border-destructive/30 bg-destructive-soft p-3 text-xs text-destructive"><p class="font-bold">활성 클립 오류</p><p v-for="error in selectedDetail.errors" :key="error.clip_uid" class="mt-1">{{ error.clip_uid }} · {{ error.reason }}</p></div>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto">
            <div v-if="!orderedClips.length" class="grid h-full place-items-center p-8 text-sm text-muted-foreground">클립을 추가해 주세요.</div>
            <div v-for="(clip, index) in orderedClips" v-else :key="clip.clip_uid" class="group border-b border-border/50 px-3 py-1.5" :class="!clip.enabled ? 'bg-muted/30 opacity-70' : ''">
              <div class="flex items-center gap-2">
                <button type="button" class="grid size-8 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary hover:bg-primary/20 disabled:opacity-40" :disabled="!clip.file_exists" @click="toggleClipAudio(selectedDetail.voice_key, clip)">
                  <Pause v-if="playingKey === `${selectedDetail.voice_key}:${clip.clip_uid}`" :size="14" /><Play v-else :size="14" />
                </button>
                <span class="w-6 shrink-0 text-center text-[11px] font-bold text-muted-foreground">{{ index + 1 }}</span>
                <div class="min-w-0 flex-1">
                  <p class="truncate text-sm">{{ clip.original_filename }}</p>
                  <p v-if="clipSecondaryLabel(clip)" class="mt-0.5 truncate text-[10px] text-muted-foreground">{{ clipSecondaryLabel(clip) }}</p>
                  <p v-if="clip.error" class="mt-0.5 truncate text-[10px] font-bold text-destructive">{{ clip.error }}</p>
                </div>
                <span v-if="clip.usage !== '전체 사용'" class="shrink-0 rounded px-1.5 py-0.5 text-[10px] font-bold" :class="clip.usage === '일부 사용' ? 'bg-warning-soft text-warning' : 'bg-muted text-muted-foreground'">{{ clip.usage }}</span>
                <span class="w-16 shrink-0 text-right text-xs tabular-nums text-muted-foreground">{{ formatClipDuration(clip.duration_ms) }}</span>
                <div class="pointer-events-none flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100">
                  <button type="button" class="grid size-7 place-items-center rounded hover:bg-muted disabled:opacity-30" :disabled="index === 0 || saving" title="위로" @click="moveClip(clip.clip_uid, -1)"><ChevronUp :size="14" /></button>
                  <button type="button" class="grid size-7 place-items-center rounded hover:bg-muted disabled:opacity-30" :disabled="index === orderedClips.length - 1 || saving" title="아래로" @click="moveClip(clip.clip_uid, 1)"><ChevronDown :size="14" /></button>
                  <button type="button" class="grid size-7 place-items-center rounded text-destructive hover:bg-destructive-soft" title="삭제" @click="deleteClip(clip)"><Trash2 :size="14" /></button>
                </div>
                <button type="button" class="relative h-5 w-9 shrink-0 rounded-full" :class="clip.enabled ? 'bg-success' : 'bg-border'" title="합성에 포함" @click="patchClip(clip, { enabled: !clip.enabled })"><span class="absolute top-0.5 size-4 rounded-full bg-card shadow transition-all" :class="clip.enabled ? 'left-[18px]' : 'left-0.5'" /></button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

  </main>
</template>
