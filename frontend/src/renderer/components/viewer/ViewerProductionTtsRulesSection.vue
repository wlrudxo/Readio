<script setup lang="ts">
import { computed, ref } from "vue";
import { ChevronDown, Trash2, Volume2 } from "lucide-vue-next";
import ViewerPanelSection from "./ViewerPanelSection.vue";
import type { TtsRuleItem, TtsRulesPreviewPayload } from "./ViewerWorkspaceProduction.types";

const props = defineProps<{
  collapsed: boolean;
  projectCollapsed: boolean;
  globalCollapsed: boolean;
  ready: boolean;
  loading: boolean;
  saving: boolean;
  message: string;
  previewing: boolean;
  previewInput: string;
  previewResult: TtsRulesPreviewPayload | null;
  sampleGenerating: boolean;
  sampleMessage: string;
  sampleAudioSource: string;
  projectRules: TtsRuleItem[];
  globalRules: TtsRuleItem[];
}>();

const emit = defineEmits<{
  retry: [];
  toggle: [];
  "toggle-project": [];
  "toggle-global": [];
  "update-preview-input": [value: string];
  preview: [];
  "generate-sample": [payload?: { useRandomSeed?: boolean }];
  "add-rule": [scope: "global" | "project", mode: "literal" | "regex" | "skip"];
  "remove-rule": [ruleUiId: string];
  "update-mode": [ruleUiId: string, event: Event];
  "update-pattern": [ruleUiId: string, event: Event];
  "persist-pattern": [];
  "update-replace": [ruleUiId: string, event: Event];
  "persist-replace": [];
  "update-pause": [ruleUiId: string, event: Event];
  "persist-pause": [];
}>();

function handlePreviewInput(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLTextAreaElement)) return;
  emit("update-preview-input", target.value);
}

const previewOpen = ref(false);
const groups = computed(() => [
  { scope: "project" as const, label: "프로젝트", rules: props.projectRules, collapsed: props.projectCollapsed },
  { scope: "global" as const, label: "전역", rules: props.globalRules, collapsed: props.globalCollapsed },
]);
const modeLabels = { literal: "문자", regex: "정규식", skip: "skip" } as const;
const inputClass = "h-8 min-w-0 flex-1 rounded-md border border-border/70 bg-card px-2 text-sm text-foreground outline-none focus:border-primary";
const smallButtonClass = "rounded-md border border-border/70 bg-card px-2 py-1 text-[11px] font-semibold text-soft-foreground transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50";

function isLockedRule(rule: TtsRuleItem) {
  return rule.id === "default-scene-break-skip";
}
</script>

<template>
  <ViewerPanelSection
    title="읽기 규칙"
    :summary="`프로젝트 ${projectRules.length} · 전역 ${globalRules.length}`"
    :collapsed="collapsed"
    @toggle="emit('toggle')"
  >
    <template #actions>
      <span v-if="saving || message" class="text-[11px] text-faint-foreground">{{ saving ? "저장 중…" : message }}</span>
    </template>
    <template #persistent>
      <div v-show="!collapsed" class="border-t border-border/50 px-4 py-2.5">
        <slot name="ruby" />
      </div>
    </template>

    <p v-if="loading" class="text-sm text-faint-foreground">불러오는 중…</p>
    <button v-else-if="!ready" type="button" class="text-sm text-primary" @click="emit('retry')">다시 불러오기</button>
    <div v-for="group in ready ? groups : []" :key="group.scope">
      <div class="flex items-center gap-2">
        <button type="button" class="flex min-w-0 flex-1 items-center gap-1.5 text-left" @click="group.scope === 'project' ? emit('toggle-project') : emit('toggle-global')">
          <ChevronDown :size="14" class="shrink-0 text-faint-foreground transition-transform" :class="group.collapsed ? '-rotate-90' : ''" />
          <span class="text-sm font-medium text-soft-foreground">{{ group.label }}</span>
          <span class="text-xs text-faint-foreground">{{ group.rules.length }}</span>
        </button>
        <div v-if="!group.collapsed" class="flex items-center gap-2 text-[11px] font-semibold text-muted-foreground">
          <button v-for="(label, mode) in modeLabels" :key="mode" type="button" class="hover:text-primary" @click="emit('add-rule', group.scope, mode)">+ {{ label }}</button>
        </div>
      </div>
      <ul v-if="!group.collapsed" class="mt-2 space-y-1.5">
        <li v-if="group.rules.length === 0" class="text-sm text-faint-foreground">규칙 없음</li>
        <li v-for="rule in group.rules" :key="rule.uiId" class="flex items-center gap-1.5">
          <span class="w-9 shrink-0 text-[11px] text-faint-foreground">{{ modeLabels[rule.mode as keyof typeof modeLabels] ?? rule.mode }}</span>
          <input
            :class="inputClass"
            type="text"
            aria-label="패턴"
            :value="rule.pattern"
            @input="emit('update-pattern', rule.uiId, $event)"
            @blur="emit('persist-pattern')"
          >
          <span class="shrink-0 text-xs text-faint-foreground">→</span>
          <input
            v-if="rule.mode !== 'skip'"
            :class="inputClass"
            type="text"
            aria-label="치환"
            :value="rule.replace"
            @input="emit('update-replace', rule.uiId, $event)"
            @blur="emit('persist-replace')"
          >
          <label v-else class="flex min-w-0 flex-1 items-center gap-1 text-xs text-faint-foreground">
            <input
              :class="inputClass"
              type="number"
              min="0"
              step="100"
              aria-label="쉼(ms)"
              :value="rule.pauseMs ?? 1200"
              @input="emit('update-pause', rule.uiId, $event)"
              @blur="emit('persist-pause')"
            >
            ms
          </label>
          <button
            type="button"
            class="flex size-7 shrink-0 items-center justify-center rounded-md text-faint-foreground transition-colors hover:bg-destructive-soft hover:text-destructive disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-faint-foreground"
            :title="isLockedRule(rule) ? '기본 규칙은 삭제할 수 없습니다' : '규칙 삭제'"
            :disabled="isLockedRule(rule)"
            @click="emit('remove-rule', rule.uiId)"
          >
            <Trash2 :size="14" />
          </button>
        </li>
      </ul>
    </div>

    <div v-if="ready">
      <button type="button" class="flex items-center gap-1.5 text-left" @click="previewOpen = !previewOpen">
        <ChevronDown :size="14" class="shrink-0 text-faint-foreground transition-transform" :class="previewOpen ? '' : '-rotate-90'" />
        <span class="text-sm font-medium text-soft-foreground">미리보기</span>
      </button>
      <div v-if="previewOpen" class="mt-2 space-y-2">
        <textarea
          class="min-h-20 w-full rounded-lg border border-border/70 bg-card px-3 py-2 text-sm text-foreground outline-none focus:border-primary"
          :value="previewInput"
          placeholder="원문"
          @input="handlePreviewInput"
        />
        <div class="flex items-center gap-1.5">
          <button type="button" :class="smallButtonClass" :disabled="previewing || sampleGenerating" @click="emit('preview')">
            {{ previewing ? "적용 중…" : "변환" }}
          </button>
          <button type="button" :class="smallButtonClass" class="inline-flex items-center gap-1" :disabled="previewing || sampleGenerating || !previewInput.trim()" @click="emit('generate-sample', { useRandomSeed: false })">
            <Volume2 :size="12" />{{ sampleGenerating ? "생성 중…" : "음성" }}
          </button>
          <button type="button" :class="smallButtonClass" class="inline-flex items-center gap-1" :disabled="previewing || sampleGenerating || !previewInput.trim()" @click="emit('generate-sample', { useRandomSeed: true })">
            <Volume2 :size="12" />랜덤 시드
          </button>
        </div>
        <p v-if="previewResult" class="whitespace-pre-wrap border-l-2 border-primary/40 pl-3 text-sm text-soft-foreground">
          {{ previewResult.skip_tts ? `읽지 않음 (${previewResult.pause_ms ?? 1200}ms 쉼)` : (previewResult.tts_text || "") }}
        </p>
        <p v-if="sampleMessage" class="text-xs text-muted-foreground">{{ sampleMessage }}</p>
        <audio v-if="sampleAudioSource" :src="sampleAudioSource" controls class="w-full" />
      </div>
    </div>
  </ViewerPanelSection>
</template>
