<script setup lang="ts">
import { t } from "../../i18n";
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
  { key: "maxRefSeconds", get label() { return t("settingsTtsPanel.maxReferenceS"); }, min: 1, max: 120, step: 0.5 },
  { key: "refNormalizeDb", get label() { return t("settingsTtsPanel.normalizeDB"); }, min: -60, max: 0, step: 0.5 },
];
const pauseFields: NumberField[] = [
  { key: "sameSpeakerPauseMs", get label() { return t("settingsTtsPanel.sameParagraph"); }, min: 0, max: 10000, step: 10 },
  { key: "paragraphBreakPauseMs", get label() { return t("settingsTtsPanel.newParagraph"); }, min: 0, max: 10000, step: 10 },
  { key: "speakerChangePauseMs", get label() { return t("settingsTtsPanel.speakerChange"); }, min: 0, max: 10000, step: 10 },
];
const optionalFields: Array<{ key: OptionalKey; label: string; max: number }> = [
  { key: "truncationFactor", get label() { return t("settings.truncation"); }, max: 2 },
  { key: "rescaleK", get label() { return t("settings.rescale", "k"); }, max: 10 },
  { key: "rescaleSigma", get label() { return t("settings.rescale", "sigma"); }, max: 20 },
];

const inputClass = "h-8 w-28 rounded-md border border-input bg-background px-2.5 text-right text-sm tabular-nums";
const selectClass = "h-8 rounded-md border border-input bg-background px-2 text-sm";
const sampleSummary = computed(() => [
  selectedModel.value.label,
  `${props.ttsSettingsDraft.numSteps} steps`,
  `seed ${props.ttsSettingsDraft.seedBase}`,
  ...(isMeanFlow.value ? [] : [`${t("settings.speakerCfg")} ${props.ttsSettingsDraft.cfgScaleSpeaker}`]),
].join(" · "));
</script>

<template>
  <div class="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
    <div class="space-y-6">
      <SettingsGroup :title="t('settingsTtsPanel.model')">
        <SettingsRow :label="t('settingsTtsPanel.generationModel')" :hint="isMeanFlow ? t('settingsTtsPanel.recommendedSteps', selectedModel.defaultSteps) : undefined">
          <select :class="selectClass" :value="ttsSettingsDraft.checkpoint" @change="emit('selectTtsModel', ($event.target as HTMLSelectElement).value)">
            <option v-for="model in ttsModels" :key="model.checkpoint" :value="model.checkpoint">{{ model.label }}</option>
          </select>
        </SettingsRow>
        <SettingsRow :label="t('settingsTtsPanel.steps')">
          <input type="number" min="1" max="100" :class="inputClass" :value="ttsSettingsDraft.numSteps" @change="emit('updateTtsNumberSetting', 'numSteps', $event)">
        </SettingsRow>
        <SettingsRow :label="t('settingsTtsPanel.workers')">
          <input type="number" min="1" max="4" step="1" :class="inputClass" :value="ttsSettingsDraft.irodoriWorkerCount" @change="emit('updateTtsNumberSetting', 'irodoriWorkerCount', $event)">
        </SettingsRow>
        <SettingsRow :label="t('settingsTtsPanel.baseSeed')">
          <input type="number" step="1" :class="inputClass" :value="ttsSettingsDraft.seedBase" @change="emit('updateTtsNumberSetting', 'seedBase', $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup :title="t('settingsTtsPanel.referenceVoice')">
        <SettingsRow v-for="field in referenceFields" :key="field.key" :label="field.label">
          <input type="number" :min="field.min" :max="field.max" :step="field.step" :class="inputClass" :value="ttsSettingsDraft[field.key]" @change="emit('updateTtsNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup v-if="!isMeanFlow" :title="t('settingsTtsPanel.sampling')">
        <SettingsRow :label="t('settings.cfg')">
          <select :class="selectClass" :value="ttsSettingsDraft.cfgGuidanceMode" @change="emit('updateTtsSelectSetting', 'cfgGuidanceMode', $event)">
            <option value="independent">{{ t("settings.independent") }}</option>
            <option value="alternating">{{ t("settings.alternating") }}</option>
          </select>
        </SettingsRow>
        <SettingsRow :label="t('settings.speakerCfg')">
          <input type="number" min="0" max="20" step="0.1" :class="inputClass" :value="ttsSettingsDraft.cfgScaleSpeaker" @change="emit('updateTtsNumberSetting', 'cfgScaleSpeaker', $event)">
        </SettingsRow>
        <SettingsRow v-for="field in optionalFields" :key="field.key" :label="field.label">
          <input type="number" min="0.01" :max="field.max" step="0.01" :placeholder="t('sidebarPlayer.off')" :class="inputClass" :value="ttsSettingsDraft[field.key] ?? ''" @change="emit('updateTtsOptionalNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <SettingsGroup :title="t('settingsTtsPanel.sentencePausesMs')">
        <SettingsRow v-for="field in pauseFields" :key="field.key" :label="field.label">
          <input type="number" :min="field.min" :max="field.max" :step="field.step" :class="inputClass" :value="ttsSettingsDraft[field.key]" @change="emit('updateTtsNumberSetting', field.key, $event)">
        </SettingsRow>
      </SettingsGroup>

      <!-- Save bar stays in view while scrolling the long form. -->
      <div class="sticky bottom-0 z-10 -mx-1 flex items-center justify-end gap-2 rounded-xl border border-border/70 bg-card/95 px-3 py-2 shadow-md backdrop-blur">
        <span v-if="ttsSettingsMessage" class="mr-auto text-xs text-muted-foreground">{{ ttsSettingsMessage }}</span>
        <span v-else-if="ttsSettingsDirty" class="mr-auto text-xs font-semibold text-warning">{{ t("settingsTtsPanel.unsavedChanges") }}</span>
        <span v-else class="mr-auto text-xs text-muted-foreground">{{ t("settingsTtsPanel.defaultsForNewAudioInAll") }}</span>
        <button
          type="button"
          class="h-8 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent"
          @click="emit('resetTtsSettingsDraft')"
        >
          {{ t("settingsTtsPanel.restoreDefaults") }}
        </button>
        <button
          type="button"
          class="h-8 rounded-md bg-primary px-4 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
          :disabled="!ttsSettingsDirty"
          @click="emit('saveTtsSettings')"
        >
          {{ t("libraryBookNotes.save") }}
        </button>
      </div>
    </div>

    <div class="lg:sticky lg:top-0">
      <SettingsGroup :title="t('settingsTtsPanel.listenToSample')">
        <div class="space-y-3 p-4">
          <select
            :value="selectedSampleVoice"
            class="h-8 w-full rounded-md border border-input bg-background px-2 text-sm"
            :aria-label="t('settingsTtsPanel.voice')"
            @change="emit('update:selectedSampleVoice', ($event.target as HTMLSelectElement).value)"
          >
            <option v-for="voice in referenceVoices" :key="voice.id" :value="voice.path">
              {{ t("settingsTtsPanel.voiceSummary", voice.label, voice.clip_count ?? 0, Number(voice.effective_duration_sec ?? 0).toFixed(1)) }}
            </option>
          </select>
          <textarea
            :value="sampleText"
            rows="4"
            class="w-full resize-y rounded-md border border-input bg-background px-3 py-2 text-sm leading-6"
            :placeholder="t('settingsTtsPanel.testSentence')"
            :aria-label="t('settingsTtsPanel.testSentence')"
            @input="emit('update:sampleText', ($event.target as HTMLTextAreaElement).value)"
          />
          <p class="truncate text-xs text-muted-foreground" :title="sampleSummary">{{ sampleSummary }}</p>
          <div class="flex gap-2">
            <button
              type="button"
              class="inline-flex h-9 items-center gap-1.5 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent"
              :title="t('settingsTtsPanel.randomizeSeed')"
              @click="emit('setRandomSampleSeed')"
            >
              <Dices :size="14" />
              {{ t("settingsTtsPanel.randomSeed") }}
            </button>
            <button
              type="button"
              class="h-9 flex-1 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="sampleGenerating || !selectedSampleVoice || !sampleText.trim()"
              @click="emit('generateTtsSample')"
            >
              {{ sampleGenerating ? t("settingsTtsPanel.generating") : t("settingsTtsPanel.generateSample") }}
            </button>
          </div>
          <p v-if="sampleMessage" class="text-xs text-muted-foreground">{{ sampleMessage }}</p>
          <audio v-if="sampleResult && sampleAudioSource" :src="sampleAudioSource" controls class="w-full" />
        </div>
      </SettingsGroup>
    </div>
  </div>
</template>
