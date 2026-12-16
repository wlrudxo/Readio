import { t } from "../../i18n";
import { computed, nextTick, ref, type Ref } from "vue";
import { fetchJson } from "../../lib/api";
import { useToastStore } from "../../store/toastStore";
import type { VoiceSourceClip } from "../../store/voiceTestStore";
import type { LibraryVoice, VoiceSourceSet } from "./voiceTestTypes";

export function useVoiceTestRegistration(options: {
  sourceSet: Ref<VoiceSourceSet | null>;
  selectedSourceClips: Readonly<Ref<VoiceSourceClip[]>>;
  clearSourceClipsAfterRegistration: () => Promise<boolean>;
  onImported: (voiceId: string) => void;
}) {
  const { sourceSet, selectedSourceClips, clearSourceClipsAfterRegistration, onImported } = options;
  const toastStore = useToastStore();
  const importingVoice = ref(false);
  const registerOpen = ref(false);
  const registerKey = ref("");
  const registerName = ref("");
  const registerKeyInputEl = ref<HTMLInputElement | null>(null);
  const registerTargetMode = ref<"new" | "existing">("new");
  const registerWriteMode = ref<"append" | "replace">("append");
  const registerExistingVoiceId = ref("");
  const registerLibraryVoices = ref<LibraryVoice[]>([]);
  const registerLibraryLoading = ref(false);

  const selectedRegisterVoice = computed(() =>
    registerLibraryVoices.value.find((voice) => voice.id === registerExistingVoiceId.value) ?? null,
  );

  const registerKeyConflict = computed(() => {
    const key = registerKey.value.trim().toLowerCase();
    return key ? registerLibraryVoices.value.find((voice) => voice.id.toLowerCase() === key) ?? null : null;
  });

  const canConfirmRegister = computed(() => {
    if (importingVoice.value || selectedSourceClips.value.length === 0) return false;
    return registerTargetMode.value === "existing"
      ? Boolean(registerExistingVoiceId.value)
      : Boolean(registerKey.value.trim()) && !registerKeyConflict.value;
  });

  function asciiSlug(value: string) {
    const slug = value
      .normalize("NFKD")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
    return slug || "voice";
  }

  async function openRegisterDialog() {
    if (selectedSourceClips.value.length === 0) return;
    const label = sourceSet.value?.label || "voice";
    registerName.value = label;
    registerKey.value = asciiSlug(label);
    registerTargetMode.value = "new";
    registerWriteMode.value = "append";
    registerExistingVoiceId.value = "";
    registerOpen.value = true;
    registerLibraryLoading.value = true;
    try {
      const payload = await fetchJson<{ items?: LibraryVoice[] }>(
        "/voices/library",
        undefined,
        t("voiceSourceTestTab.couldNotLoadVoices"),
      );
      registerLibraryVoices.value = payload.items ?? [];
      if (registerLibraryVoices.value.length > 0) registerTargetMode.value = "existing";
    } catch (error) {
      registerLibraryVoices.value = [];
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? error.message : t("voiceSourceTestTab.couldNotLoadVoices"),
        durationMs: 3600,
      });
    } finally {
      registerLibraryLoading.value = false;
    }
    if (registerTargetMode.value === "new") {
      void nextTick(() => registerKeyInputEl.value?.focus());
    }
  }

  function selectNewRegisterMode() {
    registerTargetMode.value = "new";
    void nextTick(() => registerKeyInputEl.value?.focus());
  }

  async function confirmRegister() {
    if (!canConfirmRegister.value) return;
    const existingMode = registerTargetMode.value === "existing";
    const replace = existingMode && registerWriteMode.value === "replace";
    const voiceId = existingMode ? registerExistingVoiceId.value : registerKey.value.trim();
    importingVoice.value = true;
    try {
      const requestBody: Record<string, unknown> = {
        file_paths: selectedSourceClips.value.map((clip) => clip.source_path),
        voice_key: voiceId,
        replace,
      };
      if (!existingMode) {
        requestBody.display_name = registerName.value.trim() || voiceId;
      }
      const payload = await fetchJson<{
        item?: { id?: string };
        imported?: unknown[];
        skipped?: unknown[];
      }>(
        "/voices/library/import-files",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(requestBody),
        },
        t("voiceTestRegistration.voiceRegistrationFailed"),
      );
      onImported(payload.item?.id ?? "");
      const sourceListCleared = await clearSourceClipsAfterRegistration();
      const importedCount = payload.imported?.length ?? 0;
      const skippedCount = payload.skipped?.length ?? 0;
      const action = replace ? t("voiceTestRegistration.replace") : existingMode ? t("voiceSourceTestTab.add") : t("voiceTestRegistration.register");
      toastStore.pushToast({
        type: "success",
        message: t("voiceTestRegistration.registrationResult", importedCount, action, skippedCount ? t("voice.duplicates", skippedCount) : "", sourceListCleared ? t("voice.cleared") : ""),
        durationMs: 2600,
      });
      registerOpen.value = false;
    } catch (error) {
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? error.message : t("voiceTestRegistration.voiceRegistrationFailed"),
        durationMs: 3600,
      });
    } finally {
      importingVoice.value = false;
    }
  }


  return {


    importingVoice,


    registerOpen,


    registerKey,


    registerName,


    registerKeyInputEl,


    registerTargetMode,


    registerWriteMode,


    registerExistingVoiceId,


    registerLibraryVoices,


    registerLibraryLoading,


    selectedRegisterVoice,


    registerKeyConflict,


    canConfirmRegister,


    openRegisterDialog,


    selectNewRegisterMode,


    confirmRegister,


  };
}
