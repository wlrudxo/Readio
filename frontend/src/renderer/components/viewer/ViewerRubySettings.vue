<script setup lang="ts">
import { t } from "../../i18n";
import { ref, watch } from "vue";
import { fetchJson } from "../../lib/api";
import { useToastStore } from "../../store/toastStore";

type Correction = { base: string; reading_raw: string; reading: string };
type Settings = { enabled: boolean; corrections: Correction[] };
const props = defineProps<{ bookId: string }>();
const emit = defineEmits<{ saved: []; ready: [value: boolean] }>();
const settings = ref<Settings | null>(null);
const busy = ref(false);
const errorMessage = ref("");
const toast = useToastStore();
const endpoint = () => `/books/${encodeURIComponent(props.bookId)}/tts-rules/ruby`;
let generation = 0;
watch(() => Boolean(settings.value) && !busy.value && !errorMessage.value, (ready) => emit("ready", ready), { immediate: true });

watch(() => props.bookId, async () => {
  const token = ++generation;
  settings.value = null;
  busy.value = true;
  errorMessage.value = "";
  try {
    const result = await fetchJson<Settings>(endpoint());
    if (token === generation) settings.value = result;
  } catch (error) {
    if (token === generation) errorMessage.value = String(error);
  } finally {
    if (token === generation) busy.value = false;
  }
}, { immediate: true });

async function updateEnabled(event: Event) {
  if (busy.value || !settings.value) return;
  const input = event.target as HTMLInputElement;
  const proposed = { ...settings.value, enabled: input.checked };
  const token = generation;
  busy.value = true;
  errorMessage.value = "";
  try {
    const saved = await fetchJson<Settings>(endpoint(), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(proposed),
    });
    if (token !== generation) return;
    settings.value = saved;
    toast.pushToast({ type: "success", message: t("rubySettings.rubyReadingsApplied") });
    emit("saved");
  } catch (error) {
    if (token === generation) {
      input.checked = settings.value.enabled;
      errorMessage.value = String(error);
    }
  } finally {
    if (token === generation) busy.value = false;
  }
}
</script>

<template>
  <div>
    <div class="flex items-center justify-between gap-3 text-sm text-soft-foreground">
      <label class="flex min-w-0 items-center gap-2">
        <input
          type="checkbox"
          :checked="settings?.enabled ?? false"
          :disabled="busy || !settings"
          class="size-4 shrink-0 rounded border-border/70 text-primary focus:ring-primary/20 disabled:opacity-50"
          @change="updateEnabled"
        >
        <span>{{ t("rubySettings.useEPUBRubyReadings") }}</span>
      </label>
      <span v-if="busy" class="shrink-0 text-xs text-muted-foreground">{{ t("libraryBookNotes.saving") }}</span>
    </div>
    <p v-if="errorMessage" role="alert" class="mt-2 text-xs text-destructive">{{ errorMessage }}</p>
  </div>
</template>
