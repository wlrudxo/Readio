<script setup lang="ts">
import { FolderOpen, Play } from "lucide-vue-next";
import { storeToRefs } from "pinia";

import type { AppSettings, CompletionSoundId, CompletionSoundOption } from "../../store/appSettingsStore";
import { APP_THEMES, useUiStore } from "../../store/uiStore";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsRow from "./SettingsRow.vue";
import SettingsSwitch from "./SettingsSwitch.vue";
import type { MaintenanceResult } from "./settingsTypes";

defineProps<{
  appSettings: AppSettings;
  appSettingsErrors: string[];
  completionSoundOptions: CompletionSoundOption[];
  dataDirCurrent: string;
  dataDirDraft: string;
  dataDirConfigPath: string;
  dataDirDirty: boolean;
  dataDirMessage: string;
  dataDirSaving: boolean;
  maintenanceBusy: "update" | "reset" | "rebuild" | "metadata" | "orphan-scan" | "orphan-cleanup" | null;
  orphanMediaResult: MaintenanceResult | null;
  formatBytes: (value: number | null | undefined) => string;
}>();

const emit = defineEmits<{
  "update:dataDirDraft": [value: string];
  openDataDir: [];
  pickDataDir: [];
  saveDataDir: [];
  updateAppSetting: [patch: Partial<AppSettings>];
  previewCompletionSound: [];
  updateDocumentV2Projects: [];
  rebuildAllSegments: [];
  regenerateAllMetadata: [];
  scanOrphanGeneratedMedia: [];
  cleanupOrphanGeneratedMedia: [];
  resetGeneratedArtifacts: [];
}>();

const uiStore = useUiStore();
const { appTheme } = storeToRefs(uiStore);

const buttonClass = "h-8 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50";
const dangerButtonClass = "h-8 rounded-md border border-destructive/45 px-3 text-xs font-semibold text-destructive transition-colors hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-50";
</script>

<template>
  <div class="space-y-6">
    <div
      v-if="appSettingsErrors.length > 0"
      class="rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-3 text-sm text-destructive"
    >
      <p v-for="message in appSettingsErrors" :key="message">{{ message }}</p>
    </div>

    <SettingsGroup title="표시">
      <SettingsRow label="테마">
        <div class="inline-flex rounded-md border border-border/70 bg-background p-0.5">
          <button
            v-for="theme in APP_THEMES"
            :key="theme.id"
            type="button"
            class="h-7 rounded px-3 text-xs font-semibold transition-colors"
            :class="appTheme === theme.id ? 'bg-primary text-primary-foreground' : 'text-soft-foreground hover:bg-accent'"
            :title="theme.description"
            @click="uiStore.setAppTheme(theme.id)"
          >
            {{ theme.label }}
          </button>
        </div>
      </SettingsRow>
      <SettingsRow label="시각 에셋 숨기기" hint="표지와 본문 이미지를 숨깁니다.">
        <SettingsSwitch
          label="시각 에셋 숨기기"
          :model-value="appSettings.hideVisualAssets"
          @update:model-value="emit('updateAppSetting', { hideVisualAssets: $event })"
        />
      </SettingsRow>
      <SettingsRow label="라이브러리 진행률 항상 표시" hint="끄면 카드에 마우스를 올릴 때만 보입니다.">
        <SettingsSwitch
          label="라이브러리 진행률 항상 표시"
          :model-value="appSettings.libraryProgressAlwaysVisible"
          @update:model-value="emit('updateAppSetting', { libraryProgressAlwaysVisible: $event })"
        />
      </SettingsRow>
    </SettingsGroup>

    <SettingsGroup title="알림">
      <SettingsRow label="음성 생성 완료 알림음">
        <template v-if="appSettings.completionSoundEnabled">
          <select
            class="h-8 w-56 rounded-md border border-input bg-background px-2 text-xs"
            :value="appSettings.completionSoundId"
            @change="emit('updateAppSetting', { completionSoundId: ($event.target as HTMLSelectElement).value as CompletionSoundId })"
          >
            <option v-for="sound in completionSoundOptions" :key="sound.id" :value="sound.id">{{ sound.label }}</option>
          </select>
          <button type="button" :class="buttonClass" title="미리듣기" aria-label="미리듣기" @click="emit('previewCompletionSound')">
            <Play :size="13" />
          </button>
        </template>
        <SettingsSwitch
          label="음성 생성 완료 알림음"
          :model-value="appSettings.completionSoundEnabled"
          @update:model-value="emit('updateAppSetting', { completionSoundEnabled: $event })"
        />
      </SettingsRow>
    </SettingsGroup>

    <SettingsGroup title="데이터 폴더">
      <div class="space-y-2 px-4 py-3">
        <div class="flex gap-2">
          <input
            :value="dataDirDraft"
            type="text"
            class="h-8 min-w-0 flex-1 rounded-md border border-input bg-background px-2.5 font-mono text-xs"
            placeholder="데이터 폴더 경로"
            :title="dataDirConfigPath ? `로컬 설정: ${dataDirConfigPath}` : undefined"
            @input="emit('update:dataDirDraft', ($event.target as HTMLInputElement).value)"
          >
          <button type="button" :class="buttonClass" title="탐색기에서 열기" aria-label="탐색기에서 열기" @click="emit('openDataDir')">
            <FolderOpen :size="14" />
          </button>
          <button type="button" :class="buttonClass" @click="emit('pickDataDir')">변경</button>
          <button
            type="button"
            class="h-8 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="dataDirSaving || !dataDirDirty"
            @click="emit('saveDataDir')"
          >
            {{ dataDirSaving ? "저장 중..." : "저장" }}
          </button>
        </div>
        <p v-if="dataDirDirty" class="text-xs text-muted-foreground">
          현재 적용 중: <span class="font-mono">{{ dataDirCurrent || "-" }}</span>
        </p>
        <p v-if="dataDirMessage" class="text-xs text-foreground">{{ dataDirMessage }}</p>
      </div>
    </SettingsGroup>

    <SettingsGroup title="유지보수">
      <SettingsRow label="전체 프로젝트 최신화" hint="구버전 문서 산출물만 현재 형식으로 갱신합니다.">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('updateDocumentV2Projects')">
          {{ maintenanceBusy === "update" ? "최신화 중..." : "실행" }}
        </button>
      </SettingsRow>
      <SettingsRow label="전체 세그먼트 재생성" hint="라벨과 기존 음성은 유지합니다.">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('rebuildAllSegments')">
          {{ maintenanceBusy === "rebuild" ? "재생성 중..." : "실행" }}
        </button>
      </SettingsRow>
      <SettingsRow label="전체 메타정보 다시 조회" hint="ISBN·레이블·권수를 도서 카탈로그에서 다시 가져옵니다.">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('regenerateAllMetadata')">
          {{ maintenanceBusy === "metadata" ? "조회 중..." : "실행" }}
        </button>
      </SettingsRow>
      <SettingsRow label="연결 안 된 음성·미디어 정리" hint="현재 세그먼트에 연결되지 않은 생성 음성과 export 파일을 찾습니다.">
        <template #below>
          <p v-if="orphanMediaResult" class="mt-1 text-xs tabular-nums text-soft-foreground">
            후보 {{ orphanMediaResult.orphan_count ?? 0 }}개 · {{ formatBytes(orphanMediaResult.size_bytes) }} · 프로젝트 {{ orphanMediaResult.affected_book_count ?? 0 }}개
          </p>
        </template>
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('scanOrphanGeneratedMedia')">
          {{ maintenanceBusy === "orphan-scan" ? "검사 중..." : "검사" }}
        </button>
        <button type="button" :class="dangerButtonClass" :disabled="maintenanceBusy !== null" @click="emit('cleanupOrphanGeneratedMedia')">
          {{ maintenanceBusy === "orphan-cleanup" ? "정리 중..." : "정리" }}
        </button>
      </SettingsRow>
      <SettingsRow label="전체 산출물 초기화" hint="모든 책의 생성 음성, timeline, 라벨을 삭제합니다." tone="danger">
        <button type="button" :class="dangerButtonClass" :disabled="maintenanceBusy !== null" @click="emit('resetGeneratedArtifacts')">
          {{ maintenanceBusy === "reset" ? "초기화 중..." : "초기화" }}
        </button>
      </SettingsRow>
    </SettingsGroup>
  </div>
</template>
