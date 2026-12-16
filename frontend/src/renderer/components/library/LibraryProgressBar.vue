<script setup lang="ts">
import { t, locale, translateMessage } from "../../i18n";
import { computed } from "vue";
import { useHoverTooltip } from "../../composables/useHoverTooltip";
import type { LibraryBookItem } from "../../store/libraryStore";

// `overlay` draws the bar over a cover image (light marks on a dark scrim).
const props = defineProps<{ book: LibraryBookItem; showLabel?: boolean; overlay?: boolean }>();
const { showTooltip, hideTooltip } = useHoverTooltip();
const studio = computed(() => props.book.studio_progress);
const listening = computed(() => props.book.listening);
const textOnly = computed(() => listening.value?.total_ms === 0);
const percentText = (percent: number) => `${Number(percent.toFixed(1))}%`;
const remaining = computed(() => {
  const ms = listening.value?.remaining_ms;
  if (ms == null) return "";
  const minutes = Math.ceil(ms / 60_000);
  return minutes >= 60 ? t("libraryProgressBar.hoursLeft", Math.floor(minutes / 60), minutes % 60) : t("libraryProgressBar.minutesLeft", minutes);
});

const description = computed(() => {
  if (props.book.source_kind === "project") {
    const progress = studio.value;
    if (!progress) return props.book.progress_error ?? t("libraryProgressBar.calculatingProductionProgress");
    const total = progress.segment_count;
    const generated = total ? percentText(progress.generated_count / total * 100) : "0%";
    const production = t("libraryProgressBar.audioGenerated", generated, progress.generated_count.toLocaleString(locale.value), total.toLocaleString(locale.value))
      + (progress.local_count < progress.generated_count
        ? t("libraryProgressBar.localCoverage", percentText(progress.local_count / total * 100))
        : "");
    const position = progress.position_status === "resolved"
      ? t("libraryProgressBar.positionSentence", percentText(progress.position_percent!), progress.position_segment_no)
      : progress.position_ui ? translateMessage(progress.position_ui) : t("libraryProgressBar.noSavedPosition");
    return `${production}\n${position}`;
  }
  const progress = listening.value;
  if (!progress) return t("libraryProgressBar.noListeningProgressAvailableRefreshThe");
  if (textOnly.value) return t("libraryProgressBar.textOnlyNoAudio");
  if (!progress.position_resolved) return t("libraryProgressBar.savedPositionNotFoundInThis");
  const status = progress.has_position ? t("libraryProgressBar.listenedDuration", percentText(progress.percent!)) : t("libraryProgressBar.notStarted");
  return `${status} · ${remaining.value}`;
});

/** The numbers behind the bar, short enough to sit under a cover. */
const label = computed(() => {
  if (props.book.source_kind === "project") {
    const progress = studio.value;
    if (!progress) return props.book.progress_error ? t("libraryProgressBar.couldNotLoadProgress") : t("libraryMetadataDialog.calculating");
    const percent = (count: number) => (progress.segment_count ? Math.floor(count / progress.segment_count * 100) : 0);
    const parts = [t("libraryProgressBar.generated", percent(progress.generated_count))];
    if (progress.local_count < progress.generated_count) parts.push(t("libraryProgressBar.thisPC", percent(progress.local_count)));
    if (progress.position_status === "resolved") parts.push(t("library.listenedPercent", Math.floor(progress.position_percent!)));
    return parts.join(" · ");
  }
  const progress = listening.value;
  if (textOnly.value) return t("library.textOnly");
  if (!progress?.position_resolved) return t("libraryProgressBar.checkPosition");
  const status = progress.has_position ? `${Math.floor(progress.percent!)}%` : t("libraryProgressBar.notStarted");
  return `${status} · ${remaining.value}`;
});

const contractError = computed(() => props.book.source_kind === "project"
  ? props.book.progress_error || studio.value?.position_status === "unresolved"
  : !listening.value || !listening.value.position_resolved);
</script>

<template>
  <span
    class="block rounded py-1 outline-none focus-visible:ring-2 focus-visible:ring-primary/50"
    role="img"
    tabindex="0"
    :aria-label="description"
    @mouseenter="showTooltip($event, description)"
    @mouseleave="hideTooltip"
    @focus="showTooltip($event, description)"
    @blur="hideTooltip"
  >
    <span v-if="!textOnly && (studio || listening)" class="relative block h-1.5 rounded-full" :class="[overlay ? 'bg-white/25' : 'bg-muted', contractError ? 'ring-1 ring-warning' : '']">
      <span class="absolute inset-0 overflow-hidden rounded-full">
        <template v-if="book.source_kind === 'project' && studio">
          <!-- Generated elsewhere (faint), then the part playable on this PC on top. -->
          <span
            v-for="range in studio.generated_ranges"
            :key="`g${range.start}`"
            class="absolute inset-y-0"
            :class="overlay ? 'bg-white/35' : 'bg-primary/15'"
            :style="{ left: `${range.start / studio.segment_count * 100}%`, width: `${(range.end - range.start) / studio.segment_count * 100}%` }"
          />
          <span
            v-for="range in studio.local_ranges"
            :key="`l${range.start}`"
            class="absolute inset-y-0"
            :class="overlay ? 'bg-white/75' : 'bg-primary/35'"
            :style="{ left: `${range.start / studio.segment_count * 100}%`, width: `${(range.end - range.start) / studio.segment_count * 100}%` }"
          />
        </template>
        <span v-else-if="listening?.position_resolved" class="block h-full" :class="overlay ? 'bg-white' : 'bg-primary'" :style="{ width: `${listening.percent}%` }" />
      </span>
      <span
        v-if="studio?.position_status === 'resolved'"
        class="absolute top-1/2 h-3 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-success ring-1"
        :class="overlay ? 'ring-black/40' : 'ring-card'"
        :style="{ left: `${studio.position_percent}%` }"
      />
    </span>
    <span
      v-if="(showLabel || textOnly) && label"
      class="mt-1 block truncate text-[11px] tabular-nums"
      :class="overlay ? 'font-semibold text-white/90' : 'text-faint-foreground'"
    >{{ label }}</span>
  </span>
</template>
