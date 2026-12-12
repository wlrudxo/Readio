<script setup lang="ts">
import { Dices } from "lucide-vue-next";
import { computed } from "vue";

import { getTtsModel, ttsModels } from "../../lib/ttsModels";
import type { TtsAppSettings } from "../../store/appSettingsStore";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsRow from "./SettingsRow.vue";
import type { ReferenceVoiceItem, TtsSampleResult } from "./settingsTypes";

type NumberKey = keyof Omit<TtsAppSettings, "checkpoint" | "modelSteps" | "precisionMode" | "cfgGuidanceMode" | "truncationFactor" | "rescaleK" | "rescaleSigma">;
type OptionalKey = "truncationFactor" | "rescaleK" | "rescaleSigma";
type NumberField = { key: NumberKey; label: string; min: number; max: number; step: number };

const props = defineProps<{
  ttsSettingsDraft: TtsAppSettings;
  ttsSettingsDirty: boolean;
  ttsSettingsMessage: string;
  referenceVoices: ReferenceVoiceItem[];
  selectedSampleVoice: string;
  sampleText: string;
  sampleGenerating: boolean;
  sampleMessage: string;
  sampleResult: TtsSampleResult | null;
  sampleAudioSource: string;
}>();

const emit = defineEmits<{
  resetTtsSettingsDraft: [];
  saveTtsSettings: [];
  updateTtsNumberSetting: [key: NumberKey, event: Event];
  selectTtsModel: [checkpoint: string];
  updateTtsOptionalNumberSetting: [key: OptionalKey, event: Event];
  updateTtsSelectSetting: [key: "cfgGuidanceMode", event: Event];
  "update:selectedSampleVoice": [value: string];
  "update:sampleText": [value: string];
  setRandomSampleSeed: [];
  generateTtsSample: [];
}>();

const selectedModel = computed(() => getTtsModel(props.ttsSettingsDraft.checkpoint));
const isMeanFlow = computed(() => selectedModel.value.flowParameterization === "meanflow");

const referenceFields: NumberField[] = [
  { key: "maxRefSeconds", label: "최대 참조 길이 (초)", min: 1, max: 120, step: 0.5 },
  { key: "refNormalizeDb", label: "참조 정규화 (dB)", min: -60, max: 0, step: 0.5 },
];
const pauseFields: NumberField[] = [
  { key: "sameSpeakerPauseMs", label: "같은 문단", min: 0, max: 10000, step: 10 },
  { key: "paragraphBreakPauseMs", label: "새 문단", min: 0, max: 10000, step: 10 },
  { key: "speakerChangePauseMs", label: "화자 전환", min: 0, max: 10000, step: 10 },
];
const optionalFields: Array<{ key: OptionalKey; label: string; max: number }> = [
  { key: "truncationFactor", label: "Truncation", max: 2 },
  { key: "rescaleK", label: "Rescale k", max: 10 },
  { key: "rescaleSigma", label: "Rescale sigma", max: 20 },
];

const inputClass = "h-8 w-28 rounded-md border border-input bg-background px-2.5 text-right text-sm tabular-nums";
const selectClass = "h-8 rounded-md border border-input bg-background px-2 text-sm";
const sampleSummary = computed(() => [
  selectedModel.value.label,
  `${props.ttsSettingsDraft.numSteps} steps`,
  `seed ${props.ttsSettingsDraft.seedBase}`,
  ...(isMeanFlow.value ? [] : [`speaker CFG ${props.ttsSettingsDraft.cfgScaleSpeaker}`]),
].join(" · "));
</script>

<template>
  <div class="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
    <div class="space-y-6">
      <SettingsGroup title="모델">
        <SettingsRow label="생성 모델" :hint="isMeanFlow ? `${selectedModel.defaultSteps}스텝 권장 · 샘플링 설정은 적용되지 않습니다.` : undefined">
          <select :class="selectClass" :value="ttsSettingsDraft.checkpoint" @change="emit('selectTtsModel', ($event.target as HTMLSelectElement).value)">
            <option v-for="model in ttsModels" :key="model.checkpoint" :value="model.checkpoint">{{ model.label }}</option>
          </select>
        </SettingsRow>
        <SettingsRow label="Step 수">
          <input type="number" min="1" max="100" :class="inputClass" :value="ttsSettingsDraft.numSteps" @change="emit('updateTtsNumberSetting', 'numSteps', $event)">
        </SettingsRow>
        <SettingsRow label="Worker 수">
          <input type="number" min="1" max="4" step="1" :class="inputClass" :value="ttsSettingsDraft.irodoriWorkerCount" @change="emit('updateTtsNumberSetting', 'irodoriWorkerCount', $event)">
        </SettingsRow>
        <SettingsRow label="시드 기준값">
          <input type="number" step="1" :class="inputClass" :value="ttsSettingsDraft.seedBase" @change="emit('updateTtsNumberSetting', 'seedBase', $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup title="참조 음성">
        <SettingsRow v-for="field in referenceFields" :key="field.key" :label="field.label">
          <input type="number" :min="field.min" :max="field.max" :step="field.step" :class="inputClass" :value="ttsSettingsDraft[field.key]" @change="emit('updateTtsNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup v-if="!isMeanFlow" title="샘플링">
        <SettingsRow label="CFG mode">
          <select :class="selectClass" :value="ttsSettingsDraft.cfgGuidanceMode" @change="emit('updateTtsSelectSetting', 'cfgGuidanceMode', $event)">
            <option value="independent">independent</option>
            <option value="alternating">alternating</option>
          </select>
        </SettingsRow>
        <SettingsRow label="Speaker CFG">
          <input type="number" min="0" max="20" step="0.1" :class="inputClass" :value="ttsSettingsDraft.cfgScaleSpeaker" @change="emit('updateTtsNumberSetting', 'cfgScaleSpeaker', $event)">
        </SettingsRow>
        <SettingsRow v-for="field in optionalFields" :key="field.key" :label="field.label">
          <input type="number" min="0.01" :max="field.max" step="0.01" placeholder="off" :class="inputClass" :value="ttsSettingsDraft[field.key] ?? ''" @change="emit('updateTtsOptionalNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup title="문장 사이 쉼 (ms)">
        <SettingsRow v-for="field in pauseFields" :key="field.key" :label="field.label">
          <input type="number" :min="field.min" :max="field.max" :step="field.step" :class="inputClass" :value="ttsSettingsDraft[field.key]" @change="emit('updateTtsNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <!-- Save bar stays in view while scrolling the long form. -->
      <div class="sticky bottom-0 z-10 -mx-1 flex items-center justify-end gap-2 rounded-xl border border-border/70 bg-card/95 px-3 py-2 shadow-md backdrop-blur">
        <span v-if="ttsSettingsMessage" class="mr-auto text-xs text-muted-foreground">{{ ttsSettingsMessage }}</span>
        <span v-else-if="ttsSettingsDirty" class="mr-auto text-xs font-semibold text-warning">저장하지 않은 변경</span>
        <span v-else class="mr-auto text-xs text-muted-foreground">모든 책의 새 생성에 쓰이는 기본값</span>
        <button
          type="button"
          class="h-8 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent"
          @click="emit('resetTtsSettingsDraft')"
        >
          기본값으로
        </button>
        <button
          type="button"
          class="h-8 rounded-md bg-primary px-4 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="!ttsSettingsDirty"
          @click="emit('saveTtsSettings')"
        >
          저장
        </button>
      </div>
    </div>

    <div class="lg:sticky lg:top-0">
      <SettingsGroup title="샘플 들어보기">
        <div class="space-y-3 p-4">
          <select
            :value="selectedSampleVoice"
            class="h-8 w-full rounded-md border border-input bg-background px-2 text-sm"
            aria-label="음성"
            @change="emit('update:selectedSampleVoice', ($event.target as HTMLSelectElement).value)"
          >
            <option v-for="voice in referenceVoices" :key="voice.id" :value="voice.path">
              {{ voice.label }} · {{ voice.clip_count ?? 0 }}개 · {{ Number(voice.effective_duration_sec ?? 0).toFixed(1) }}초
            </option>
          </select>
          <textarea
            :value="sampleText"
            rows="4"
            class="w-full resize-y rounded-md border border-input bg-background px-3 py-2 text-sm leading-6"
            placeholder="테스트할 문장"
            aria-label="테스트할 문장"
            @input="emit('update:sampleText', ($event.target as HTMLTextAreaElement).value)"
          />
          <p class="truncate text-xs text-muted-foreground" :title="sampleSummary">{{ sampleSummary }}</p>
          <div class="flex gap-2">
            <button
              type="button"
              class="inline-flex h-9 items-center gap-1.5 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent"
              title="시드를 무작위로 바꿉니다"
              @click="emit('setRandomSampleSeed')"
            >
              <Dices :size="14" />
              랜덤 시드
            </button>
            <button
              type="button"
              class="h-9 flex-1 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="sampleGenerating || !selectedSampleVoice || !sampleText.trim()"
              @click="emit('generateTtsSample')"
            >
              {{ sampleGenerating ? "생성 중..." : "샘플 생성" }}
            </button>
          </div>
          <p v-if="sampleMessage" class="text-xs text-muted-foreground">{{ sampleMessage }}</p>
          <audio v-if="sampleResult && sampleAudioSource" :src="sampleAudioSource" controls class="w-full" />
        </div>
      </SettingsGroup>
    </div>
  </div>
</template>
