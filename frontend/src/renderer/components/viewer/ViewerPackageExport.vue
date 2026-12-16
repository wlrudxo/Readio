<script setup lang="ts">
import { t, type UiMessage } from "../../i18n";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { fetchJson, type ChapterSegmentRange } from "../../lib/api";
import { hasElectron, invokeElectron } from "../../lib/electronBridge";
import ViewerPanelSection from "./ViewerPanelSection.vue";

type PackageChapter = ChapterSegmentRange & {
  included: boolean;
  previously_exported: boolean;
  action: "reuse" | "rebuild" | "new" | "blocked" | "text";
  reason_code: UiMessage["code"];
};
type PackagePreview = {
  book_id: string;
  package_version: number;
  base_package: { path: string; package_version: number; available: boolean } | null;
  chapters: PackageChapter[];
  counts: { reuse: number; rebuild: number; new: number; blocked: number };
  can_export: boolean;
  warning_codes: UiMessage["code"][];
};
type PackageExportResult = {
  path: string;
  package_version: number;
  chapter_count: number;
  reused_chapter_count: number;
  rendered_chapter_count: number;
};

const props = defineProps<{ bookId: string; generating?: boolean; chapterRanges: ChapterSegmentRange[] }>();
const chapterTitles = computed(() => new Map(props.chapterRanges.map(range => [range.chapter_uid, range.chapter_title])));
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
const actionLabels = { reuse: t("packageExport.reuse"), rebuild: t("packageExport.rebuild"), new: t("packageExport.buildNew"), blocked: t("packageExport.incomplete"), text: t("packageExport.text") };
const headerSummary = computed(() => {
  if (!preview.value) return undefined;
  const next = `v${preview.value.package_version}`;
  return preview.value.base_package ? `v${preview.value.base_package.package_version} → ${next}` : t("packageExport.newVersion", next);
});
const inputClass = "h-8 min-w-0 flex-1 rounded-md border border-border/70 bg-card px-2 text-xs outline-none focus:border-primary disabled:opacity-50";
const textButtonClass = "text-xs text-muted-foreground hover:text-primary disabled:opacity-40";
let previewRequest = 0;
let bookContext = 0;

function chapterActionLabel(chapter: PackageChapter) {
  if (chapter.action === "text" && (!chapter.export_ready || chapter.needs_regen_count)) {
    return t("packageExport.textNoAudio");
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
    previewError.value = error instanceof Error ? error.message : t("packageExport.couldNotCheckPackageContents");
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
    if (context === bookContext) message.value = error instanceof Error ? error.message : t("packageExport.couldNotSelectPath");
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
  message.value = t("packageExport.rebuildingChangedChaptersAndSavingPackage");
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
    message.value = t("packageExport.savedVersion", result.package_version, result.chapter_count, result.reused_chapter_count, result.rendered_chapter_count);
    exported = true;
  } catch (error) {
    if (context !== bookContext) return;
    invalidatePreview(true);
    message.value = error instanceof Error ? error.message : t("packageExport.couldNotSavePackageCheckIts");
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
    if (context === bookContext) message.value = t("packageExport.packageAddedToLibraryListeningHistory");
  } catch (error) {
    if (context === bookContext) message.value = error instanceof Error ? error.message : t("packageExport.couldNotImportPackage");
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
  <ViewerPanelSection :title="t('packageExport.package')" :summary="headerSummary" :collapsed="!expanded" @toggle="toggleExpanded">
    <fieldset class="space-y-3 text-xs" :disabled="controlsDisabled">
      <div class="space-y-1">
        <span class="text-muted-foreground">{{ t("packageExport.basePackage") }}</span>
        <div class="flex gap-1.5">
          <input v-model="basePackagePath" :class="inputClass" :placeholder="t('packageExport.lastExport')" :aria-label="t('packageExport.existingPackagePath')" @change="loadPreview(true)" @keyup.enter="loadPreview(true)">
          <button v-if="hasElectron" type="button" class="rounded-md border border-border/70 bg-card px-2 disabled:opacity-40" @click="pickPath('package')">{{ t("packageExport.select") }}</button>
        </div>
        <div class="flex justify-between">
          <button type="button" :class="textButtonClass" :disabled="!basePackagePath" @click="useLatestPackage">{{ t("packageExport.useLastExport") }}</button>
          <button type="button" :class="textButtonClass" :disabled="previewLoading" @click="loadPreview()">{{ previewLoading ? t("packageExport.checking") : t("packageExport.checkAgain") }}</button>
        </div>
      </div>
      <p v-if="props.generating" role="status" class="text-muted-foreground">{{ t("packageExport.generatingAudio") }}</p>
      <p v-if="previewError" role="alert" class="break-words text-destructive">{{ previewError }}</p>
      <div v-if="preview" class="space-y-2" :class="{ 'opacity-50': !previewCurrent }" :aria-busy="previewLoading">
        <p v-if="preview.base_package" class="break-all text-[11px] text-faint-foreground" :title="preview.base_package.path">
          <span v-if="!preview.base_package.available" class="text-warning">{{ t("packageExport.noExistingFile") }} </span>{{ preview.base_package.path }}
        </p>
        <p class="text-soft-foreground">
          {{ t("packageExport.audioSummary", preview.counts.reuse, preview.counts.new, preview.counts.rebuild) }}<template v-if="preview.counts.blocked"> · <span class="text-destructive">{{ t("packageExport.incompleteCount", preview.counts.blocked) }}</span></template>
        </p>
        <ul class="max-h-64 space-y-1 overflow-y-auto">
          <li v-for="chapter in preview.chapters" :key="chapter.chapter_uid">
            <label class="flex items-center gap-2" :title="t(chapter.reason_code)">
              <input type="checkbox" class="size-3.5" :checked="chapter.included" :disabled="previewLoading || !previewCurrent || chapter.previously_exported || !chapter.export_ready || Boolean(chapter.needs_regen_count)" @change="toggleChapter(chapter, ($event.target as HTMLInputElement).checked)">
              <span class="min-w-0 flex-1 truncate text-soft-foreground">{{ chapterTitles.get(chapter.chapter_uid) || chapter.chapter_title || t("packageExport.untitled") }}</span>
              <span class="shrink-0 text-faint-foreground">{{ chapterActionLabel(chapter) }}</span>
            </label>
          </li>
        </ul>
        <p v-for="warning in preview.warning_codes" :key="warning" class="text-warning">{{ t(warning) }}</p>
      </div>
      <div class="space-y-1">
        <span class="text-muted-foreground">{{ t("packageExport.saveFolder") }}</span>
        <div class="flex gap-1.5">
          <input v-model="outputDirectory" :class="inputClass" :placeholder="t('packageExport.defaultExportFolder')" :aria-label="t('packageExport.packageFolder')">
          <button v-if="hasElectron" type="button" class="rounded-md border border-border/70 bg-card px-2 disabled:opacity-40" @click="pickPath('folder')">{{ t("packageExport.folder") }}</button>
        </div>
      </div>
      <button type="button" class="w-full rounded-lg border border-primary px-3 py-2 text-sm font-semibold text-primary transition-colors hover:bg-primary/5 disabled:opacity-40" :disabled="!canExport" @click="exportPackage">
        {{ busy ? t("packageExport.processing") : preview?.base_package ? t("packageExport.updatePackage") : selected?.length ? t("packageExport.createPackage") : t("packageExport.createReadingPackage") }}
      </button>
      <p v-if="message" role="status" class="break-words text-soft-foreground">{{ message }}</p>
      <p v-if="exportedPath" class="break-all text-faint-foreground">{{ exportedPath }}</p>
      <button v-if="exportedPath" type="button" class="w-full rounded-lg border border-border/70 bg-card px-3 py-2 text-sm text-soft-foreground disabled:opacity-40" @click="addToShelf">{{ t("packageExport.applyToLibrary") }}</button>
    </fieldset>
  </ViewerPanelSection>
</template>
