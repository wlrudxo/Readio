<script setup lang="ts">
import { t } from "../../i18n";
import { computed } from "vue";
import {
  viewerFontFamilyOptions,
  viewerThemeOptions,
  type ViewerSettings,
} from "../../types/viewerSettings";

const props = defineProps<{
  settings: ViewerSettings;
  canProduce: boolean;
  settingsErrors?: string[];
}>();

const emit = defineEmits<{
  "update-settings": [patch: Partial<ViewerSettings>];
  "reset-settings": [];
}>();

function updateNumberSetting(key: keyof ViewerSettings, event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-settings", { [key]: Number(target.value) });
}

function updateBooleanSetting(key: keyof ViewerSettings, event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-settings", { [key]: target.checked });
}

function updateTheme(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  emit("update-settings", { theme: target.value as ViewerSettings["theme"] });
}

const sliders: Array<{ key: "fontScale" | "lineHeight" | "contentMaxWidth" | "paragraphSpacing"; label: string; min: number; max: number; step: number; format: (value: number) => string }> = [
  { key: "fontScale", get label() { return t("settingsPanel.fontSize"); }, min: 75, max: 160, step: 5, format: (value) => `${value}%` },
  { key: "lineHeight", get label() { return t("settingsPanel.lineHeight"); }, min: 1.2, max: 2.4, step: 0.05, format: (value) => value.toFixed(2) },
  { key: "contentMaxWidth", get label() { return t("settingsPanel.textWidth"); }, min: 560, max: 1600, step: 20, format: (value) => `${value}px` },
  { key: "paragraphSpacing", get label() { return t("settingsPanel.paragraphGap"); }, min: 0, max: 32, step: 1, format: (value) => `${value}px` },
];

const toggles = computed(() => [
  { key: "ttsSegmentsEnabled" as const, get label() { return t("settingsPanel.selectSentences"); }, visible: true },
  { key: "segmentStatusEnabled" as const, get label() { return t("settingsPanel.generationColors"); }, visible: props.canProduce },
  { key: "followPlaybackSegment" as const, get label() { return t("settingsPanel.followPlayback"); }, visible: true },
  { key: "ignoreBookStyles" as const, get label() { return t("settingsPanel.ignoreBookCSS"); }, visible: true },
  { key: "justifyText" as const, get label() { return t("settingsPanel.justify"); }, visible: true },
  { key: "showTocChapterTitles" as const, get label() { return t("settingsPanel.showSubheadings"); }, visible: true },
].filter((toggle) => toggle.visible));

const selectClass = "h-9 w-full rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary";

function updateFontFamily(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  emit("update-settings", { fontFamily: target.value as ViewerSettings["fontFamily"] });
}
</script>

<template>
  <div class="space-y-3">
    <div v-if="props.settingsErrors?.length" class="rounded-lg border border-destructive/30 bg-destructive-soft px-3 py-2 text-xs leading-5 text-destructive">
      <p v-for="message in props.settingsErrors" :key="message">{{ message }}</p>
    </div>

    <section class="space-y-3 rounded-xl border border-border/60 bg-card/75 px-4 py-3">
      <div class="flex items-center justify-between">
        <p class="text-sm font-semibold text-foreground">{{ t("settingsAppPanel.display") }}</p>
        <button type="button" class="text-xs text-muted-foreground hover:text-primary" @click="emit('reset-settings')">{{ t("settingsPanel.restoreDefaults") }}</button>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <label class="space-y-1">
          <span class="text-xs text-muted-foreground">{{ t("settingsAppPanel.theme") }}</span>
          <select :class="selectClass" :value="props.settings.theme" @change="updateTheme">
            <option v-for="option in viewerThemeOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="text-xs text-muted-foreground">{{ t("settingsPanel.font") }}</span>
          <select :class="selectClass" :value="props.settings.fontFamily" @change="updateFontFamily">
            <option v-for="option in viewerFontFamilyOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
        </label>
      </div>
      <label v-for="slider in sliders" :key="slider.key" class="block space-y-1">
        <div class="flex items-center justify-between text-xs">
          <span class="text-muted-foreground">{{ slider.label }}</span>
          <span class="tabular-nums text-soft-foreground">{{ slider.format(props.settings[slider.key]) }}</span>
        </div>
        <input
          class="w-full accent-primary"
          type="range"
          :min="slider.min"
          :max="slider.max"
          :step="slider.step"
          :value="props.settings[slider.key]"
          @input="updateNumberSetting(slider.key, $event)"
        >
      </label>
    </section>

    <section class="rounded-xl border border-border/60 bg-card/75 px-4 py-2">
      <label v-for="toggle in toggles" :key="toggle.key" class="flex items-center justify-between gap-4 border-b border-border/40 py-2.5 last:border-b-0">
        <span class="text-sm text-foreground">{{ toggle.label }}</span>
        <input type="checkbox" class="size-4 accent-primary" :checked="props.settings[toggle.key]" @change="updateBooleanSetting(toggle.key, $event)">
      </label>
    </section>
  </div>
</template>
