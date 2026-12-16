<script setup lang="ts">
import { t } from "../../i18n";
import { computed } from "vue";
import ViewerPanelSection from "./ViewerPanelSection.vue";
import type { TtsSegmentViewItem } from "./ViewerWorkspaceProduction.types";

const props = defineProps<{
  collapsed: boolean;
  ttsStatusEnabled: boolean;
  loadingTtsSegment: boolean;
  selectedTtsSegment: TtsSegmentViewItem | null;
  hasTtsSegments: boolean;
  formatDurationSeconds: (durationMs: number | null | undefined) => string;
}>();

const emit = defineEmits<{
  toggle: [];
}>();

const audioLengthLabel = computed(() => {
  if (!props.selectedTtsSegment?.has_segment_audio || !props.selectedTtsSegment?.duration_ms) {
    return "-";
  }
  return props.formatDurationSeconds(props.selectedTtsSegment.duration_ms);
});

const statusToneClassMap: Record<string, string> = {
  neutral: "bg-sidebar text-muted-foreground",
  info: "bg-info-soft text-info",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-destructive/15 text-destructive",
};

const selectedStatusLabel = computed(() => {
  const segment = props.selectedTtsSegment;
  if (!segment) return "";
  if (segment.needs_regen || segment.stale) {
    const reasons = segment.change_reasons ?? {};
    const labels = Object.entries(changeReasonLabelMap)
      .filter(([key]) => Boolean(reasons[key as keyof typeof reasons]))
      .map(([, label]) => t("segmentsSection.mismatch", label));
    if (labels.length > 0) {
      return labels.join(", ");
    }
  }
  if (segment.status_category) return t(`segment.${segment.status_category}` as Parameters<typeof t>[0]);
  return (segment.generated ? t("segmentsSection.generated") : t("batchGenerateSection.notGenerated"));
});

const selectedStatusToneClass = computed(() => {
  const tone = props.selectedTtsSegment?.status_tone || (props.selectedTtsSegment?.generated ? "success" : "neutral");
  return statusToneClassMap[String(tone)] || statusToneClassMap.neutral;
});

const generationBlockReasonLabelMap: Record<string, string> = {
  missing_speaker: t("segmentsSection.noSpeakerLabel"),
  missing_voice: t("segmentsSection.noReferenceVoice"),
  invalid_voice_asset: t("segmentsSection.anActiveVoiceClipIsMissing"),
  non_text: t("segmentsSection.notATextSegment"),
};

const changeReasonLabelMap: Record<string, string> = {
  character_changed: t("segmentsSection.speaker"),
  voice_changed: t("settingsTtsPanel.voice"),
  voice_asset_changed: t("segmentsSection.voiceClips"),
  tts_changed: "TTS",
  generation_settings_changed: t("sidebarNav.settings"),
};

const generationBlockReasonLabel = computed(() => {
  if (!props.selectedTtsSegment) return "";
  const reason = props.selectedTtsSegment.generation_block_reason || "";
  return generationBlockReasonLabelMap[reason] || "";
});

const selectedSegmentNo = computed(() => {
  if (!props.selectedTtsSegment) return null;
  return props.selectedTtsSegment.segment_no;
});

const readsDifferently = computed(() => {
  const segment = props.selectedTtsSegment;
  return Boolean(segment && segment.tts_text && segment.tts_text !== segment.text);
});

function voiceLabel(refAudio: string | null | undefined) {
  return refAudio ? refAudio.replace(/^voice:/, "") : "-";
}

const hasGeneratedVoiceSnapshot = computed(() => {
  return Boolean(props.selectedTtsSegment?.generated && props.selectedTtsSegment?.generated_voice);
});
</script>

<template>
  <ViewerPanelSection
    :title="t('segmentsSection.selectedSentence')"
    :summary="selectedTtsSegment ? `#${selectedSegmentNo}` : undefined"
    :collapsed="collapsed"
    @toggle="emit('toggle')"
  >
    <p v-if="!ttsStatusEnabled" class="text-sm text-faint-foreground">{{ t("segmentsSection.enableSentenceSelectionInReaderSettings") }}</p>
    <p v-else-if="loadingTtsSegment && !selectedTtsSegment" class="text-sm text-faint-foreground">{{ t("libraryBookNotes.loading") }}</p>
    <template v-else-if="selectedTtsSegment">
      <span class="inline-block rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="selectedStatusToneClass">{{ selectedStatusLabel }}</span>
      <p class="whitespace-pre-wrap text-sm leading-6 text-foreground">{{ selectedTtsSegment.text }}</p>
      <div v-if="readsDifferently" class="border-l-2 border-primary/40 pl-3">
        <p class="text-xs text-faint-foreground">{{ t("segmentsSection.reading") }}</p>
        <p class="whitespace-pre-wrap text-sm leading-6 text-soft-foreground">{{ selectedTtsSegment.tts_text }}</p>
      </div>
      <p v-else-if="selectedTtsSegment.skip_tts" class="text-xs text-faint-foreground">{{ t("segmentsSection.skip") }}</p>
      <dl class="grid grid-cols-[3.5rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-xs">
        <dt class="text-faint-foreground">{{ t("segmentsSection.speaker") }}</dt>
        <dd class="text-foreground">{{ selectedTtsSegment.speaker_name || "-" }}</dd>
        <dt class="text-faint-foreground">{{ t("settingsTtsPanel.voice") }}</dt>
        <dd class="break-all text-foreground">{{ voiceLabel(selectedTtsSegment.ref_audio) }}</dd>
        <template v-if="hasGeneratedVoiceSnapshot && selectedTtsSegment.current_ref_audio !== selectedTtsSegment.generated_ref_audio">
          <dt class="text-faint-foreground">{{ t("segmentsSection.currentVoice") }}</dt>
          <dd class="break-all text-warning">{{ voiceLabel(selectedTtsSegment.current_ref_audio) }}</dd>
        </template>
        <dt class="text-faint-foreground">{{ t("segmentsSection.duration") }}</dt>
        <dd class="text-foreground">{{ audioLengthLabel }}</dd>
        <template v-if="generationBlockReasonLabel">
          <dt class="text-faint-foreground">{{ t("segmentsSection.unavailable") }}</dt>
          <dd class="text-destructive">{{ generationBlockReasonLabel }}</dd>
        </template>
      </dl>
      <details v-if="selectedTtsSegment.generated_voice" class="text-xs text-muted-foreground">
        <summary class="cursor-pointer text-faint-foreground">{{ t("segmentsSection.voiceSourceAtGeneration") }}</summary>
        <p class="mt-1.5">
          {{ t("segmentsSection.clipRevision", selectedTtsSegment.generated_voice.clip_count ?? "-", Number(selectedTtsSegment.generated_voice.effective_reference_seconds ?? 0).toFixed(1), selectedTtsSegment.generated_voice.asset_revision ?? "-") }}
        </p>
        <p class="mt-1 break-all font-mono text-[10px] text-faint-foreground">{{ selectedTtsSegment.generated_voice.asset_fingerprint || "-" }}</p>
      </details>
    </template>
    <p v-else-if="!hasTtsSegments" class="text-sm text-faint-foreground">{{ t("segmentsSection.noSegmentsHere") }}</p>
    <p v-else class="text-sm text-faint-foreground">{{ t("segmentsSection.selectASentenceInTheText") }}</p>
  </ViewerPanelSection>
</template>
