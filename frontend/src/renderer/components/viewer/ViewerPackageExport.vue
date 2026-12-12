<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { fetchJson, type ChapterSegmentRange } from "../../lib/api";
import { hasElectron, invokeElectron } from "../../lib/electronBridge";
import ViewerPanelSection from "./ViewerPanelSection.vue";

type PackageChapter = ChapterSegmentRange & {
  included: boolean;
  previously_exported: boolean;
  action: "reuse" | "rebuild" | "new" | "blocked" | "text";
  reason: string;
};
type PackagePreview = {
  book_id: string;
  package_version: number;
  base_package: { path: string; package_version: number; available: boolean } | null;
  chapters: PackageChapter[];
  counts: { reuse: number; rebuild: number; new: number; blocked: number };
  can_export: boolean;
  warnings: string[];
};
type PackageExportResult = {
  path: string;
  package_version: number;
  chapter_count: number;
  reused_chapter_count: number;
  rendered_chapter_count: number;
};

const props = defineProps<{ bookId: string; generating?: boolean }>();
const preview = ref<PackagePreview | null>(null);
const selected = ref<string[] | null>(null);
const basePackagePath = ref("");
const outputDirectory = ref("");
const expanded = ref(false);
const busy = ref(false);
const previewLoading = ref(false);
const previewCurrent = ref(false);
const previewError = ref("");
const message = ref("");
const exportedPath = ref("");
const controlsDisabled = computed(() => busy.value || props.generating);
const canExport = computed(() => previewCurrent.value && preview.value?.can_export && !previewLoading.value && !controlsDisabled.value);
const actionLabels = { reuse: "재사용", rebuild: "변경 조립", new: "새 조립", blocked: "미완성", text: "본문" };
const headerSummary = computed(() => {
  if (!preview.value) return undefined;
  const next = `v${preview.value.package_version}`;
  return preview.value.base_package ? `v${preview.value.base_package.package_version} → ${next}` : `새 ${next}`;
});
const inputClass = "h-8 min-w-0 flex-1 rounded-md border border-border/70 bg-card px-2 text-xs outline-none focus:border-primary disabled:opacity-50";
const textButtonClass = "text-xs text-muted-foreground hover:text-primary disabled:opacity-40";
let previewRequest = 0;
let bookContext = 0;

function chapterActionLabel(chapter: PackageChapter) {
  if (chapter.action === "text" && (!chapter.export_ready || chapter.needs_regen_count)) {
    return "본문 · 오디오 없음";
  }
  return actionLabels[chapter.action];
}

function invalidatePreview(clear = false) {
  previewRequest += 1;
  previewCurrent.value = false;
  previewLoading.value = false;
  if (clear) preview.value = null;
}

async function loadPreview(resetSelection = false) {
  if (controlsDisabled.value) return;
  if (resetSelection) selected.value = null;
  const request = ++previewRequest;
  previewCurrent.value = false;
  previewLoading.value = true;
  previewError.value = "";
  try {
    const result = await fetchJson<PackagePreview>(`/books/${encodeURIComponent(props.bookId)}/package/preview`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chapter_uids: selected.value, base_package_path: basePackagePath.value.trim() || null }),
    });
    if (request !== previewRequest) return;
    preview.value = result;
    selected.value = result.chapters.filter(chapter => chapter.included).map(chapter => chapter.chapter_uid);
    previewCurrent.value = true;
  } catch (error) {
    if (request !== previewRequest) return;
    preview.value = null;
    previewError.value = error instanceof Error ? error.message : "패키지 구성을 확인하지 못했습니다.";
  } finally {
    if (request === previewRequest) previewLoading.value = false;
  }
}

function toggleChapter(chapter: PackageChapter, checked: boolean) {
  selected.value = checked
    ? [...(selected.value ?? []), chapter.chapter_uid]
    : (selected.value ?? []).filter(uid => uid !== chapter.chapter_uid);
  void loadPreview();
}

async function pickPath(kind: "package" | "folder") {
  const context = bookContext;
  busy.value = true;
  let picked = false;
  try {
    const path = await invokeElectron<string | null>(kind === "package" ? "dialog:pick-package" : "dialog:pick-folder");
    if (context !== bookContext || !path) return;
    if (kind === "package") basePackagePath.value = path;
    else outputDirectory.value = path;
    picked = true;
  } catch (error) {
    if (context === bookContext) message.value = error instanceof Error ? error.message : "경로를 선택하지 못했습니다.";
  } finally {
    if (context === bookContext) busy.value = false;
  }
  if (picked && kind === "package") await loadPreview(true);
}

function useLatestPackage() {
  basePackagePath.value = "";
  void loadPreview(true);
}

async function exportPackage() {
  if (!canExport.value) return;
  const context = bookContext;
  busy.value = true;
  message.value = "변경된 챕터를 조립하고 패키지를 저장하는 중입니다.";
  exportedPath.value = "";
  let exported = false;
  try {
    const result = await fetchJson<PackageExportResult>(`/books/${encodeURIComponent(props.bookId)}/package/export`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chapter_uids: selected.value,
        output_dir: outputDirectory.value.trim() || null,
        base_package_path: basePackagePath.value.trim() || null,
      }),
    });
    if (context !== bookContext) return;
    basePackagePath.value = result.path;
    exportedPath.value = result.path;
    message.value = `v${result.package_version} · ${result.chapter_count}개 챕터 저장 완료 (재사용 ${result.reused_chapter_count}, 조립 ${result.rendered_chapter_count})`;
    exported = true;
  } catch (error) {
    if (context !== bookContext) return;
    invalidatePreview(true);
    message.value = error instanceof Error ? error.message : "패키지를 저장하지 못했습니다. 구성을 다시 확인해 주세요.";
  } finally {
    if (context === bookContext) busy.value = false;
  }
  if (exported) await loadPreview();
}

async function addToShelf() {
  const context = bookContext;
  busy.value = true;
  try {
    await fetchJson("/packages/import", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: exportedPath.value }),
    });
    if (context === bookContext) message.value = "패키지를 책장에 적용했습니다. 기존 감상 기록은 유지됩니다.";
  } catch (error) {
    if (context === bookContext) message.value = error instanceof Error ? error.message : "패키지를 가져오지 못했습니다.";
  } finally {
    if (context === bookContext) busy.value = false;
  }
}

function toggleExpanded() {
  expanded.value = !expanded.value;
  if (expanded.value) void loadPreview();
}

watch(basePackagePath, () => {
  invalidatePreview(true);
  selected.value = null;
  previewError.value = "";
  message.value = "";
  exportedPath.value = "";
}, { flush: "sync" });

watch(() => props.bookId, () => {
  bookContext += 1;
  invalidatePreview(true);
  busy.value = false;
  basePackagePath.value = "";
  selected.value = null;
  previewError.value = "";
  message.value = "";
  exportedPath.value = "";
  if (expanded.value) void loadPreview();
}, { flush: "sync" });

watch(() => props.generating, (generating, wasGenerating) => {
  if (generating) invalidatePreview(true);
  else if (wasGenerating && expanded.value) void loadPreview(true);
}, { flush: "sync" });

onBeforeUnmount(() => {
  bookContext += 1;
  invalidatePreview();
});
</script>

<template>
  <ViewerPanelSection title="패키지" :summary="headerSummary" :collapsed="!expanded" @toggle="toggleExpanded">
    <fieldset class="space-y-3 text-xs" :disabled="controlsDisabled">
      <div class="space-y-1">
        <span class="text-muted-foreground">기준 패키지</span>
        <div class="flex gap-1.5">
          <input v-model="basePackagePath" :class="inputClass" placeholder="직전 내보내기" aria-label="기존 패키지 경로" @change="loadPreview(true)" @keyup.enter="loadPreview(true)">
          <button v-if="hasElectron" type="button" class="rounded-md border border-border/70 bg-card px-2 disabled:opacity-40" @click="pickPath('package')">선택</button>
        </div>
        <div class="flex justify-between">
          <button type="button" :class="textButtonClass" :disabled="!basePackagePath" @click="useLatestPackage">직전 내보내기로</button>
          <button type="button" :class="textButtonClass" :disabled="previewLoading" @click="loadPreview()">{{ previewLoading ? '확인 중…' : '다시 확인' }}</button>
        </div>
      </div>
      <p v-if="props.generating" role="status" class="text-muted-foreground">음성 생성 중</p>
      <p v-if="previewError" role="alert" class="break-words text-destructive">{{ previewError }}</p>
      <div v-if="preview" class="space-y-2" :class="{ 'opacity-50': !previewCurrent }" :aria-busy="previewLoading">
        <p v-if="preview.base_package" class="break-all text-[11px] text-faint-foreground" :title="preview.base_package.path">
          <span v-if="!preview.base_package.available" class="text-warning">기존 파일 없음 · </span>{{ preview.base_package.path }}
        </p>
        <p class="text-soft-foreground">
          본문 전체 포함 · 오디오 재사용 {{ preview.counts.reuse }} · 새 조립 {{ preview.counts.new }} · 변경 조립 {{ preview.counts.rebuild }}<template v-if="preview.counts.blocked"> · <span class="text-destructive">미완성 {{ preview.counts.blocked }}</span></template>
        </p>
        <ul class="max-h-64 space-y-1 overflow-y-auto">
          <li v-for="chapter in preview.chapters" :key="chapter.chapter_uid">
            <label class="flex items-center gap-2" :title="chapter.reason">
              <input type="checkbox" class="size-3.5" :checked="chapter.included" :disabled="previewLoading || !previewCurrent || chapter.previously_exported || !chapter.export_ready || Boolean(chapter.needs_regen_count)" @change="toggleChapter(chapter, ($event.target as HTMLInputElement).checked)">
              <span class="min-w-0 flex-1 truncate text-soft-foreground">{{ chapter.chapter_title || '제목 없음' }}</span>
              <span class="shrink-0 text-faint-foreground">{{ chapterActionLabel(chapter) }}</span>
            </label>
          </li>
        </ul>
        <p v-for="warning in preview.warnings" :key="warning" class="text-warning">{{ warning }}</p>
      </div>
      <div class="space-y-1">
        <span class="text-muted-foreground">저장 폴더</span>
        <div class="flex gap-1.5">
          <input v-model="outputDirectory" :class="inputClass" placeholder="기본 내보내기 폴더" aria-label="패키지 저장 폴더">
          <button v-if="hasElectron" type="button" class="rounded-md border border-border/70 bg-card px-2 disabled:opacity-40" @click="pickPath('folder')">폴더</button>
        </div>
      </div>
      <button type="button" class="w-full rounded-lg border border-primary px-3 py-2 text-sm font-semibold text-primary transition-colors hover:bg-primary/5 disabled:opacity-40" :disabled="!canExport" @click="exportPackage">
        {{ busy ? '처리 중…' : preview?.base_package ? '패키지 갱신' : selected?.length ? '패키지 생성' : '읽기 패키지 생성' }}
      </button>
      <p v-if="message" role="status" class="break-words text-soft-foreground">{{ message }}</p>
      <p v-if="exportedPath" class="break-all text-faint-foreground">{{ exportedPath }}</p>
      <button v-if="exportedPath" type="button" class="w-full rounded-lg border border-border/70 bg-card px-3 py-2 text-sm text-soft-foreground disabled:opacity-40" @click="addToShelf">책장에 적용</button>
    </fieldset>
  </ViewerPanelSection>
</template>
