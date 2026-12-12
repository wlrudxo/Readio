<script setup lang="ts">
import { computed } from "vue";
import { getTtsModel } from "../../lib/ttsModels";
import { useAppSettingsStore } from "../../store/appSettingsStore";
import { ChevronDown } from "lucide-vue-next";
import ViewerPanelSection from "./ViewerPanelSection.vue";
import type { TtsJobManifestSummary } from "./ViewerWorkspaceProduction.types";
import type { ChapterSegmentRange } from "../../lib/api";

const appSettingsStore = useAppSettingsStore();
const tts = computed(() => appSettingsStore.appSettings.tts);
const model = computed(() => getTtsModel(tts.value.checkpoint));

const props = defineProps<{
  collapsed: boolean;
  summary?: string;
  advancedCollapsed: boolean;
  batchStartSegmentNo: number | null;
  batchEndSegmentNo: number | null;
  batchChapterUid: string;
  chapterRanges: ChapterSegmentRange[];
  loadingChapters?: boolean;
  chapterError?: string;
  generationError?: string;
  settingsReady: boolean;
  batchIncludeUnprocessed: boolean;
  batchIncludeNeedsRegen: boolean;
  batchIncludeVoiceChanged: boolean;
  batchIncludeTtsChanged: boolean;
  batchIncludeCharacterChanged: boolean;
  batchIncludeGenerationSettingsChanged: boolean;
  batchForceFullRange: boolean;
  generating: boolean;
  loadingJobManifest?: boolean;
  jobManifest?: TtsJobManifestSummary | null;
}>();

const emit = defineEmits<{
  toggle: [];
  "toggle-advanced": [];
  "update-start": [event: Event];
  "update-end": [event: Event];
  "update-chapter": [event: Event];
  "reload-chapters": [];
  "update-include-unprocessed": [value: boolean];
  "update-include-needs-regen": [value: boolean];
  "update-include-voice-changed": [value: boolean];
  "update-include-tts-changed": [value: boolean];
  "update-include-character-changed": [value: boolean];
  "update-include-generation-settings-changed": [value: boolean];
  "update-force-full-range": [value: boolean];
  generate: [];
}>();

function handleIncludeUnprocessedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-unprocessed", target.checked);
}

function handleIncludeNeedsRegenChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-needs-regen", target.checked);
}

function handleIncludeVoiceChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-voice-changed", target.checked);
}

function handleIncludeTtsChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-tts-changed", target.checked);
}

function handleIncludeCharacterChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-character-changed", target.checked);
}

function handleIncludeGenerationSettingsChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-generation-settings-changed", target.checked);
}

function handleForceFullRangeChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-force-full-range", target.checked);
}

function statusLabel(status: string | null | undefined) {
  if (status === "completed") return "완료";
  if (status === "cancelled") return "중지";
  if (status === "failed") return "실패";
  if (status === "finalizing") return "마무리";
  if (status === "running") return "진행";
  if (status === "planned") return "대기";
  if (status === "run_dir_removed") return "작업 파일 정리됨";
  return status || "-";
}

function shortJobId(jobId: string | null | undefined) {
  const normalized = String(jobId ?? "").trim();
  return normalized ? normalized.slice(0, 8) : "-";
}
</script>

<template>
  <ViewerPanelSection title="음성 생성" :summary="summary" :collapsed="collapsed" @toggle="emit('toggle')">
    <label class="block space-y-1">
      <span class="text-xs text-muted-foreground">범위</span>
      <select
        class="h-9 w-full rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        :disabled="loadingChapters || Boolean(chapterError)"
        :value="batchChapterUid"
        @change="emit('update-chapter', $event)"
      >
        <option value="">세그먼트 번호로 지정</option>
        <option v-for="chapter in chapterRanges" :key="chapter.chapter_uid" :value="chapter.chapter_uid">
          {{ chapter.chapter_title || chapter.chapter_uid }} · {{ chapter.start_segment_no }}–{{ chapter.end_segment_no }}
        </option>
      </select>
    </label>
    <div v-if="!batchChapterUid" class="flex items-center gap-2">
      <input
        class="h-9 min-w-0 flex-1 rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        type="number" min="1" placeholder="처음" aria-label="시작 세그먼트"
        :value="batchStartSegmentNo ?? ''" @input="emit('update-start', $event)"
      >
      <span class="text-sm text-faint-foreground">~</span>
      <input
        class="h-9 min-w-0 flex-1 rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        type="number" min="1" placeholder="끝" aria-label="종료 세그먼트"
        :value="batchEndSegmentNo ?? ''" @input="emit('update-end', $event)"
      >
    </div>
    <div v-if="chapterError" class="text-xs text-destructive" role="alert">
      {{ chapterError }}
      <button type="button" class="ml-1 underline" @click="emit('reload-chapters')">다시 불러오기</button>
    </div>

    <div class="space-y-1">
      <span class="text-xs text-muted-foreground">대상</span>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-soft-foreground">
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeUnprocessed" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeUnprocessedChange">
          미생성
        </label>
        <label class="flex items-center gap-1.5" title="화자·음성·읽을 내용 변경 또는 음원 누락">
          <input :checked="batchIncludeNeedsRegen" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeNeedsRegenChange">
          재생성 필요
        </label>
        <button type="button" class="ml-auto flex items-center gap-0.5 text-xs text-muted-foreground hover:text-foreground" @click="emit('toggle-advanced')">
          세부 조건
          <ChevronDown :size="13" class="transition-transform" :class="advancedCollapsed ? '' : 'rotate-180'" />
        </button>
      </div>
      <div v-if="!advancedCollapsed" class="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-lg bg-muted/60 px-3 py-2.5 text-sm text-soft-foreground">
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeCharacterChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeCharacterChangedChange">
          화자 변경
        </label>
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeVoiceChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeVoiceChangedChange">
          음성 변경
        </label>
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeTtsChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeTtsChangedChange">
          읽기·쉼 변경
        </label>
        <label class="flex items-center gap-1.5" title="모델·스텝 등 생성 설정 변경">
          <input :checked="batchIncludeGenerationSettingsChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeGenerationSettingsChangedChange">
          생성 설정 변경
        </label>
        <label class="col-span-2 flex items-center gap-1.5 border-t border-border/50 pt-1.5" title="상태 조건과 관계없이 범위의 생성 가능한 문장을 모두 처리합니다">
          <input :checked="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary" @change="handleForceFullRangeChange">
          범위 전체 재생성
        </label>
      </div>
    </div>

    <p v-if="generationError && !chapterError" role="alert" class="text-xs text-destructive">{{ generationError }}</p>
    <div class="space-y-1.5 pt-1">
      <button
        type="button"
        class="w-full rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        :disabled="generating || Boolean(generationError) || !settingsReady"
        @click="emit('generate')"
      >
        {{ generating ? '생성 중…' : '생성 대상 확인' }}
      </button>
      <p class="text-center text-[11px] text-faint-foreground">{{ model.label }} · {{ tts.numSteps }}스텝 · 시드 {{ tts.seedBase }}</p>
    </div>

    <div v-if="loadingJobManifest || props.jobManifest" class="border-t border-border/50 pt-2.5 text-xs text-muted-foreground">
      <div class="flex items-center gap-2">
        <span>최근 작업</span>
        <span class="font-semibold text-foreground">{{ loadingJobManifest ? '조회 중' : statusLabel(props.jobManifest?.status) }}</span>
        <span>처리 {{ props.jobManifest?.completed_segment_nos?.length ?? 0 }}/{{ props.jobManifest?.selected_count ?? 0 }}</span>
        <span>반영 {{ props.jobManifest?.final_segment_nos?.length ?? props.jobManifest?.published_segments?.length ?? 0 }}</span>
        <span class="ml-auto font-mono text-faint-foreground">{{ shortJobId(props.jobManifest?.job_id) }}</span>
      </div>
      <p v-if="props.jobManifest?.error?.message" class="mt-1.5 rounded-md bg-destructive-soft px-2 py-1 text-destructive">{{ props.jobManifest.error.message }}</p>
    </div>
  </ViewerPanelSection>
</template>
