<script setup lang="ts">
import { selectTtsModel } from "../lib/ttsModels";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { BadgeQuestionMark } from "lucide-vue-next";
import HelpDialog, { type HelpDialogSection } from "../components/layout/HelpDialog.vue";
import SettingsAppPanel from "../components/settings/SettingsAppPanel.vue";
import SettingsTtsPanel from "../components/settings/SettingsTtsPanel.vue";
import SettingsVoiceLibraryPanel from "../components/settings/SettingsVoiceLibraryPanel.vue";
import type {
  DataDirPayload,
  MaintenanceResult,
  ReferenceVoiceItem,
  TtsSampleResult,
} from "../components/settings/settingsTypes";
import { fetchJson } from "../lib/api";
import { playCompletionSound } from "../lib/completionSound";
import { invokeElectron, localAudioUrl } from "../lib/electronBridge";
import { runTtsStreamJob } from "../lib/ttsStreamJob";
import { buildTtsSynthesisRequestSettings } from "../lib/ttsRequest";
import { invalidateViewerDocumentCache } from "../composables/useViewerDocument";
import {
  completionSoundOptions,
  defaultTtsAppSettings,
  useAppSettingsStore,
  type TtsCfgGuidanceMode,
  type TtsAppSettings,
} from "../store/appSettingsStore";
import { useConfirmStore } from "../store/confirmStore";
import { useToastStore } from "../store/toastStore";

type SettingsTab = "app" | "tts" | "voice";
const DEFAULT_SETTINGS_TAB: SettingsTab = "app";

const route = useRoute();
const appSettingsStore = useAppSettingsStore();
const confirmStore = useConfirmStore();
const toastStore = useToastStore();
const appHelpDialogOpen = ref(false);
const ttsHelpDialogOpen = ref(false);
const ttsSettingsDraft = ref<TtsAppSettings>(cloneTtsSettings(appSettingsStore.appSettings.tts));
const ttsSettingsMessage = ref("");
const maintenanceBusy = ref<"update" | "reset" | "rebuild" | "metadata" | "orphan-scan" | "orphan-cleanup" | null>(null);

const referenceVoices = ref<ReferenceVoiceItem[]>([]);
const selectedSampleVoice = ref(appSettingsStore.appSettings.ttsSampleVoice);
const sampleText = ref("ランニング中の柔道部が通り過ぎるのを待ってから、");
const sampleGenerating = ref(false);
const sampleMessage = ref("");
const sampleResult = ref<TtsSampleResult | null>(null);
const sampleAudioRevision = ref(0);
const dataDirCurrent = ref("");
const dataDirConfigured = ref("");
const dataDirDraft = ref("");
const dataDirConfigPath = ref("");
const dataDirMessage = ref("");
const dataDirSaving = ref(false);
const orphanMediaResult = ref<MaintenanceResult | null>(null);
const appSettingsErrors = computed(() =>
  [
    appSettingsStore.appSettingsLoadError,
    appSettingsStore.appSettingsPersistError,
  ].filter(Boolean),
);

const settingsSections: Array<{
  value: SettingsTab;
  label: string;
  title: string;
}> = [
  {
    value: "app",
    label: "앱 설정",
    title: "앱 설정",
  },
  {
    value: "tts",
    label: "TTS 설정",
    title: "TTS 설정",
  },
  {
    value: "voice",
    label: "음성함 설정",
    title: "음성함 설정",
  },
];

const validTabs = new Set<SettingsTab>(settingsSections.map((section) => section.value));

const currentTab = computed<SettingsTab>(() => {
  const queryTab = route.query.tab;
  const tab = typeof queryTab === "string" ? (queryTab as SettingsTab) : DEFAULT_SETTINGS_TAB;
  return validTabs.has(tab) ? tab : DEFAULT_SETTINGS_TAB;
});

const activeSection = computed(() => {
  return (
    settingsSections.find((section) => section.value === currentTab.value) ??
    settingsSections.find((section) => section.value === DEFAULT_SETTINGS_TAB) ??
    settingsSections[0]
  );
});

const ttsSettingsDirty = computed(() => {
  return JSON.stringify(ttsSettingsDraft.value) !== JSON.stringify(appSettingsStore.appSettings.tts);
});

const sampleAudioSource = computed(() => {
  const audioPath = sampleResult.value?.audio_path;
  return audioPath ? localAudioUrl(audioPath, sampleAudioRevision.value) : "";
});

const dataDirDirty = computed(() => {
  return dataDirDraft.value.trim() !== "" && dataDirDraft.value.trim() !== dataDirConfigured.value;
});

const appHelpSections: HelpDialogSection[] = [
  {
    title: "보기와 알림",
    items: [
      {
        label: "시각 에셋 숨기기",
        description: "표지와 reader 이미지 같은 비텍스트 에셋을 숨긴다.",
      },
      {
        label: "완료 알림음",
        description: "TTS 생성 완료 시 Windows 알림음을 재생한다.",
      },
    ],
  },
  {
    title: "프로젝트 유지보수",
    items: [
      {
        label: "전체 프로젝트 최신화",
        description: "구버전이거나 stale인 document-v2 산출물만 골라 최신 계약으로 맞춘다.",
      },
      {
        label: "전체 세그먼트 재생성",
        description: "모든 프로젝트의 세그먼트 구조만 다시 만든다.",
      },
      {
        label: "전체 산출물 초기화",
        description: "생성 음성과 라벨을 지우고 문서와 세그먼트는 다시 만든다.",
      },
      {
        label: "고아 음성/미디어 정리",
        description: "현재 세그먼트와 라벨 계약에서 벗어난 생성 음성과 export 파일을 찾아 정리한다.",
      },
    ],
  },
];

const ttsHelpSections: HelpDialogSection[] = [
  {
    title: "기본 생성",
    items: [
      {
        label: "기본 step 수",
        description: "합성 반복 횟수다. 기본값은 40이며 모델별 마지막 값을 기억한다.",
      },
      {
        label: "시드 기준값",
        description: "세그먼트별 seed 계산의 시작값이다. 같은 입력과 같은 seed 기준이면 결과 재현성이 높아진다.",
      },
    ],
  },
  {
    title: "런타임",
    items: [
      {
        label: "추론 정밀도",
        description: "모델과 코덱은 CUDA에서 BF16으로 실행한다.",
      },
    ],
  },
  {
    title: "참조 음성 처리",
    items: [
      {
        label: "최대 참조 길이(초)",
        description: "reference audio에서 latent 생성에 사용할 최대 길이다. 너무 길면 처리 시간이 늘고, 짧게 자르면 화자 특성이 덜 반영될 수 있다.",
      },
      {
        label: "참조 정규화(dB)",
        description: "reference audio를 latent로 만들기 전에 맞출 음량 기준이다. 입력 음량 편차를 줄이는 역할을 한다.",
      },
    ],
  },
  {
    title: "Sampling 안정화",
    items: [
      {
        label: "Speaker CFG",
        description: "reference speaker 조건을 얼마나 강하게 적용할지 정한다. 특정 reference에서 잡성분이 복제되면 낮춰서 테스트한다.",
      },
      {
        label: "CFG mode",
        description: "기본값 independent는 조건별 CFG를 적용한다. alternating은 스텝마다 조건을 교대한다.",
      },
      {
        label: "Truncation / Rescale",
        description: "초기 노이즈와 temporal score rescale을 조절한다. Rescale k와 sigma는 둘 다 비워두거나 둘 다 입력해야 한다.",
      },
    ],
  },
  {
    title: "문장 연결",
    items: [
      {
        label: "같은 문단 pause(ms)",
        description: "같은 화자가 같은 문단 안에서 이어질 때 넣는 무음 길이다.",
      },
      {
        label: "새 문단 pause(ms)",
        description: "같은 화자라도 문단이 바뀌면 적용되는 무음 길이다.",
      },
      {
        label: "화자 전환 pause(ms)",
        description: "화자가 바뀔 때 사이에 넣는 무음 길이다. 대화 호흡을 더 분리하고 싶을 때 늘린다.",
      },
    ],
  },
];

function previewCompletionSound() {
  playCompletionSound(appSettingsStore.appSettings.completionSoundId);
}

async function loadDataDirSettings() {
  try {
    const payload = await fetchJson<DataDirPayload>(
      "/app-config/data-dir",
      undefined,
      "데이터 폴더 설정을 불러오지 못했습니다.",
    );
    dataDirCurrent.value = payload.data_dir;
    dataDirConfigured.value = payload.configured_data_dir || payload.data_dir;
    dataDirDraft.value = dataDirConfigured.value;
    dataDirConfigPath.value = payload.local_config_path;
    dataDirMessage.value = "";
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : "데이터 폴더 설정을 불러오지 못했습니다.";
  }
}

async function pickDataDir() {
  try {
    const folder = await invokeElectron<string | null>("dialog:pick-folder");
    if (folder) {
      dataDirDraft.value = folder;
      dataDirMessage.value = "";
    }
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : "폴더 선택을 열지 못했습니다.";
  }
}

async function openCurrentDataDir() {
  const target = dataDirCurrent.value || dataDirDraft.value;
  if (!target) return;
  try {
    const result = await invokeElectron<{ ok: boolean; error?: string | null }>("shell:open-path", target);
    if (!result.ok) {
      dataDirMessage.value = result.error || "데이터 폴더를 열지 못했습니다.";
    }
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : "데이터 폴더를 열지 못했습니다.";
  }
}

async function saveDataDir() {
  if (!dataDirDraft.value.trim()) {
    dataDirMessage.value = "데이터 폴더 경로를 입력하세요.";
    return;
  }
  dataDirSaving.value = true;
  try {
    const payload = await fetchJson<DataDirPayload>(
      "/app-config/data-dir",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data_dir: dataDirDraft.value.trim() }),
      },
      "데이터 폴더 설정을 저장하지 못했습니다.",
    );
    dataDirConfigured.value = payload.configured_data_dir;
    dataDirDraft.value = payload.configured_data_dir;
    dataDirConfigPath.value = payload.local_config_path;
    dataDirMessage.value = payload.restart_required
      ? "저장됨. 앱을 다시 시작하면 적용됩니다."
      : "저장됨";
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : "데이터 폴더 설정을 저장하지 못했습니다.";
  } finally {
    dataDirSaving.value = false;
  }
}

function changeTtsModel(checkpoint: string) {
  ttsSettingsDraft.value = selectTtsModel(ttsSettingsDraft.value, checkpoint);
  ttsSettingsMessage.value = "";
}

function updateTtsNumberSetting(
  key: keyof Omit<
    TtsAppSettings,
    "checkpoint" | "modelSteps" | "precisionMode" | "cfgGuidanceMode" | "truncationFactor" | "rescaleK" | "rescaleSigma"
  >,
  event: Event,
) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: Number(target.value),
  };
  ttsSettingsMessage.value = "";
}

function updateTtsOptionalNumberSetting(
  key: "truncationFactor" | "rescaleK" | "rescaleSigma",
  event: Event,
) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: target.value.trim() === "" ? null : Number(target.value),
  };
  ttsSettingsMessage.value = "";
}

function updateTtsSelectSetting(key: "cfgGuidanceMode", event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: target.value as TtsCfgGuidanceMode,
  };
  ttsSettingsMessage.value = "";
}

function openTtsHelpDialog() {
  ttsHelpDialogOpen.value = true;
}

function openAppHelpDialog() {
  appHelpDialogOpen.value = true;
}

function closeTtsHelpDialog() {
  ttsHelpDialogOpen.value = false;
}

function closeAppHelpDialog() {
  appHelpDialogOpen.value = false;
}

function cloneTtsSettings(settings: TtsAppSettings): TtsAppSettings {
  return { ...settings, modelSteps: { ...settings.modelSteps } };
}

function saveTtsSettings() {
  appSettingsStore.updateTtsSettings(ttsSettingsDraft.value);
  ttsSettingsDraft.value = cloneTtsSettings(appSettingsStore.appSettings.tts);
  ttsSettingsMessage.value = "저장됨";
}

function resetTtsSettingsDraft() {
  ttsSettingsDraft.value = cloneTtsSettings(defaultTtsAppSettings);
  ttsSettingsMessage.value = "기본값으로 초기화됨. 저장하면 적용됩니다.";
}

function formatBytes(value: number | null | undefined) {
  const bytes = Number(value ?? 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = bytes;
  let unitIndex = 0;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex += 1;
  }
  return `${size.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

async function loadReferenceVoices() {
  try {
    const payload = await fetchJson<{ items: ReferenceVoiceItem[] }>(
      "/voices/reference-files",
      undefined,
      "음성 샘플 목록을 불러오지 못했습니다.",
    );
    referenceVoices.value = payload.items ?? [];
    const savedVoice = appSettingsStore.appSettings.ttsSampleVoice;
    const hasSavedVoice = referenceVoices.value.some((item) => item.path === savedVoice);
    if (hasSavedVoice) {
      selectedSampleVoice.value = savedVoice;
    } else if (!selectedSampleVoice.value && referenceVoices.value.length > 0) {
      const firstVoice = referenceVoices.value[0].path;
      selectedSampleVoice.value = firstVoice;
      appSettingsStore.updateAppSettings({ ttsSampleVoice: firstVoice });
    }
  } catch (error) {
    sampleMessage.value = error instanceof Error ? error.message : "음성 샘플 목록을 불러오지 못했습니다.";
  }
}

function setRandomSampleSeed() {
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    seedBase: Math.floor(Math.random() * 2_000_000_000),
  };
}

async function generateTtsSample() {
  if (!selectedSampleVoice.value || !sampleText.value.trim()) {
    sampleMessage.value = "음성 샘플과 텍스트를 입력해야 합니다.";
    return;
  }

  sampleGenerating.value = true;
  sampleMessage.value = "";
  sampleResult.value = null;
  let streamJob: Awaited<ReturnType<typeof runTtsStreamJob<TtsSampleResult>>> | null = null;
  try {
    const tts = ttsSettingsDraft.value;
    streamJob = await runTtsStreamJob<TtsSampleResult>({
      endpoint: "/tts/sample/stream",
      title: "TTS 샘플 생성",
      initialDetail: "샘플 음성 생성 준비 중",
      total: 1,
      emptyBodyMessage: "샘플 생성 스트림이 비어 있습니다.",
      errorPrefix: "샘플 생성 실패",
      errorMessage: "샘플 생성에 실패했습니다.",
      progressDetail: () => "샘플 음성 합성 중",
      request: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: sampleText.value,
          ref_audio: selectedSampleVoice.value,
          ...buildTtsSynthesisRequestSettings(tts),
        }),
      },
    });

    if (!streamJob.result) {
      throw new Error("샘플 생성 결과가 없습니다.");
    }
    sampleResult.value = streamJob.result;
    sampleAudioRevision.value += 1;
    streamJob.finish("샘플 생성 완료");
  } catch (error) {
    streamJob?.fail("샘플 생성 실패");
    sampleMessage.value = error instanceof Error ? error.message : "샘플 생성에 실패했습니다.";
  } finally {
    sampleGenerating.value = false;
  }
}

async function resetGeneratedArtifacts() {
  const confirmed = await confirmStore.openConfirm({
    title: "전체 프로젝트 산출물 초기화",
    message: "원본 EPUB, 표지, 캐릭터/음성/규칙 설정은 유지하고 라벨과 음성 산출물을 삭제한 뒤 document model과 segments를 다시 생성합니다.",
    details: [
      "이미 생성된 음성 파일과 timeline/export도 삭제됩니다.",
      "수동으로 만든 세그먼트 분할 규칙은 유지됩니다.",
      "초기화 완료 후에는 각 프로젝트가 바로 열 수 있는 세그먼트 상태가 됩니다.",
    ],
    confirmText: "초기화",
    cancelText: "취소",
    tone: "danger",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "reset";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/reset-generated",
      { method: "POST" },
      "산출물 초기화에 실패했습니다.",
    );
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? `초기화 일부 실패: ${failed}개` : `초기화 및 세그먼트 재생성 완료: ${result.book_count ?? 0}개 프로젝트`,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "산출물 초기화에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function updateDocumentV2Projects() {
  const confirmed = await confirmStore.openConfirm({
    title: "전체 프로젝트 최신화",
    message: "현재 코드 기준으로 구버전이거나 stale인 document-v2 산출물만 찾아 최신 상태로 갱신합니다.",
    details: [
      "이미 최신인 프로젝트는 건너뜁니다.",
      "라벨과 segment_uid 기반 음성 파일은 보존합니다.",
    ],
    confirmText: "최신화",
    cancelText: "취소",
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "update";
  try {
    const streamJob = await runTtsStreamJob<MaintenanceResult>({
      endpoint: "/books/maintenance/update-document-v2/stream",
      request: { method: "POST" },
      title: "전체 프로젝트 최신화",
      initialDetail: "프로젝트 상태 확인 중",
      total: 1,
      emptyBodyMessage: "전체 프로젝트 최신화 응답이 비어 있습니다.",
      errorPrefix: "전체 프로젝트 최신화 실패",
      errorMessage: "전체 프로젝트 최신화에 실패했습니다.",
      completeDetail: "최신화 결과 확인 중",
      progressDetail: () => "프로젝트 document-v2 상태 확인 중",
    });
    const result = streamJob.result ?? {};
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    const updated = result.updated_count ?? 0;
    const skipped = result.skipped_count ?? 0;
    const summary = failed > 0 ? `최신화 일부 실패: ${failed}개` : `최신화 완료: ${updated}개 갱신, ${skipped}개 건너뜀`;
    streamJob.finish(summary);
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: summary,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "전체 프로젝트 최신화에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function rebuildAllSegments() {
  const confirmed = await confirmStore.openConfirm({
    title: "전체 세그먼트 재생성",
    message: "현재 책의 세그먼트 구조 재구성 버튼과 같은 로직을 모든 프로젝트에 적용합니다.",
    details: [
      "기존 speaker_labels.tsv와 segment_uid 기반 오디오 파일은 삭제하지 않습니다.",
      "세그먼트 번호나 UID가 바뀐 항목은 후속 검수가 필요할 수 있습니다.",
    ],
    confirmText: "전체 재생성",
    cancelText: "취소",
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "rebuild";
  try {
    const streamJob = await runTtsStreamJob<MaintenanceResult>({
      endpoint: "/books/maintenance/rebuild-segments/stream",
      request: { method: "POST" },
      title: "전체 세그먼트 재생성",
      initialDetail: "프로젝트 목록 확인 중",
      total: 1,
      emptyBodyMessage: "전체 세그먼트 재생성 응답이 비어 있습니다.",
      errorPrefix: "전체 세그먼트 재생성 실패",
      errorMessage: "전체 세그먼트 재생성에 실패했습니다.",
      completeDetail: "재생성 결과 확인 중",
      progressDetail: () => "프로젝트 세그먼트 재구성 중",
    });
    const result = streamJob.result ?? {};
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    streamJob.finish(failed > 0 ? `재생성 일부 실패: ${failed}개` : `재생성 완료: ${result.book_count ?? 0}개 프로젝트`);
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? `재생성 일부 실패: ${failed}개` : `재생성 완료: ${result.book_count ?? 0}개 프로젝트`,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "전체 세그먼트 재생성에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function regenerateAllMetadata() {
  const confirmed = await confirmStore.openConfirm({
    title: "전체 메타정보 재생성",
    message: "모든 프로젝트의 EPUB 메타정보와 외부 도서 정보를 다시 조회해 book.json의 메타정보를 갱신합니다.",
    details: [
      "ISBN이 EPUB에 있으면 우선 신뢰하고, 없으면 제목/저자/출간일 기준으로 후보를 고릅니다.",
      "만화판과 EPUB보다 너무 늦은 출간 후보는 자동 제외합니다.",
    ],
    confirmText: "전체 재생성",
    cancelText: "취소",
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "metadata";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/metadata/regenerate",
      { method: "POST" },
      "메타정보 재생성에 실패했습니다.",
    );
    const failed = result.errors?.length ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? `메타정보 일부 실패: ${failed}개` : `메타정보 재생성 완료: ${result.book_count ?? 0}개 프로젝트`,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "메타정보 재생성에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function scanOrphanGeneratedMedia() {
  maintenanceBusy.value = "orphan-scan";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/orphan-generated-media",
      undefined,
      "고아 음성/미디어 검사에 실패했습니다.",
    );
    orphanMediaResult.value = result;
    const failed = result.errors?.length ?? 0;
    const orphanCount = result.orphan_count ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0
        ? `검사 일부 실패: ${failed}개`
        : `검사 완료: 정리 후보 ${orphanCount}개, ${formatBytes(result.size_bytes)}`,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "고아 음성/미디어 검사에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function cleanupOrphanGeneratedMedia() {
  const orphanCount = orphanMediaResult.value?.orphan_count ?? 0;
  const confirmed = await confirmStore.openConfirm({
    title: "고아 음성/미디어 정리",
    message: "현재 세그먼트와 라벨 계약에 연결되지 않는 생성 음성, timeline 항목, export 파일을 삭제합니다.",
    details: [
      orphanCount > 0 ? `최근 검사에서 ${orphanCount}개 정리 후보 항목을 찾았습니다.` : "검사를 다시 실행한 뒤 정리합니다.",
      "원본 EPUB, 메타데이터, 세그먼트, 라벨 파일은 삭제하지 않습니다.",
    ],
    confirmText: "정리",
    cancelText: "취소",
    tone: "danger",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "orphan-cleanup";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/orphan-generated-media/cleanup",
      { method: "POST" },
      "고아 음성/미디어 정리에 실패했습니다.",
    );
    orphanMediaResult.value = result;
    const failed = result.errors?.length ?? 0;
    const deleted = result.deleted_count ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0
        ? `정리 일부 실패: ${failed}개`
        : `정리 완료: 파일 ${deleted}개 삭제, ${formatBytes(result.size_bytes)} 후보 처리`,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : "고아 음성/미디어 정리에 실패했습니다.",
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

watch(
  () => appSettingsStore.appSettings.tts,
  (value) => {
    if (!ttsSettingsDirty.value) {
      ttsSettingsDraft.value = cloneTtsSettings(value);
    }
  },
  { deep: true },
);

watch(selectedSampleVoice, (value) => {
  if (value !== appSettingsStore.appSettings.ttsSampleVoice) {
    appSettingsStore.updateAppSettings({ ttsSampleVoice: value });
  }
});

onMounted(() => {
  void loadReferenceVoices();
  void loadDataDirSettings();
});
</script>

<template>
  <section class="min-h-0 xl:h-full xl:overflow-hidden">
    <article class="min-h-0 xl:h-full xl:overflow-y-auto xl:pr-2">
      <div class="mx-auto w-full pb-8" :class="currentTab === 'tts' ? 'max-w-6xl' : 'max-w-3xl'">
        <div class="flex items-center gap-2">
          <h3 class="text-xl font-semibold tracking-tight">
            {{ activeSection.title }}
          </h3>
          <button
            v-if="currentTab === 'app' || currentTab === 'tts'"
            type="button"
            class="mt-0.5 flex size-8 items-center justify-center rounded-md border border-border/70 bg-background text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            :aria-label="currentTab === 'app' ? '앱 설정 도움말' : 'TTS 설정 도움말'"
            @click="currentTab === 'app' ? openAppHelpDialog() : openTtsHelpDialog()"
          >
            <BadgeQuestionMark :size="16" />
          </button>
        </div>
        <div class="mt-5">
          <SettingsAppPanel
            v-if="currentTab === 'app'"
            v-model:data-dir-draft="dataDirDraft"
            :app-settings="appSettingsStore.appSettings"
            :app-settings-errors="appSettingsErrors"
            :completion-sound-options="completionSoundOptions"
            :data-dir-current="dataDirCurrent"
            :data-dir-config-path="dataDirConfigPath"
            :data-dir-dirty="dataDirDirty"
            :data-dir-message="dataDirMessage"
            :data-dir-saving="dataDirSaving"
            :maintenance-busy="maintenanceBusy"
            :orphan-media-result="orphanMediaResult"
            :format-bytes="formatBytes"
            @open-data-dir="openCurrentDataDir"
            @pick-data-dir="pickDataDir"
            @save-data-dir="saveDataDir"
            @update-app-setting="appSettingsStore.updateAppSettings($event)"
            @preview-completion-sound="previewCompletionSound"
            @update-document-v2-projects="updateDocumentV2Projects"
            @rebuild-all-segments="rebuildAllSegments"
            @regenerate-all-metadata="regenerateAllMetadata"
            @scan-orphan-generated-media="scanOrphanGeneratedMedia"
            @cleanup-orphan-generated-media="cleanupOrphanGeneratedMedia"
            @reset-generated-artifacts="resetGeneratedArtifacts"
          />

          <SettingsTtsPanel
            v-else-if="currentTab === 'tts'"
            v-model:selected-sample-voice="selectedSampleVoice"
            v-model:sample-text="sampleText"
            :tts-settings-draft="ttsSettingsDraft"
            :tts-settings-dirty="ttsSettingsDirty"
            :tts-settings-message="ttsSettingsMessage"
            :reference-voices="referenceVoices"
            :sample-generating="sampleGenerating"
            :sample-message="sampleMessage"
            :sample-result="sampleResult"
            :sample-audio-source="sampleAudioSource"
            @reset-tts-settings-draft="resetTtsSettingsDraft"
            @save-tts-settings="saveTtsSettings"
            @select-tts-model="changeTtsModel"
            @update-tts-number-setting="updateTtsNumberSetting"
            @update-tts-optional-number-setting="updateTtsOptionalNumberSetting"
            @update-tts-select-setting="updateTtsSelectSetting"
            @set-random-sample-seed="setRandomSampleSeed"
            @generate-tts-sample="generateTtsSample"
          />

          <SettingsVoiceLibraryPanel
            v-else-if="currentTab === 'voice'"
            :app-settings="appSettingsStore.appSettings"
            @update-app-setting="appSettingsStore.updateAppSettings($event)"
          />

        </div>
      </div>
    </article>
  </section>

  <HelpDialog
    :open="appHelpDialogOpen"
    title="앱 설정 도움말"
    :sections="appHelpSections"
    @close="closeAppHelpDialog"
  />

  <HelpDialog
    :open="ttsHelpDialogOpen"
    title="TTS 설정 도움말"
    :sections="ttsHelpSections"
    @close="closeTtsHelpDialog"
  />
</template>
