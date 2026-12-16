import { t } from "../../i18n";
import { onBeforeUnmount, ref, watch } from "vue";
import { fetchJson } from "../../lib/api";
import type { AudiobookCharacter, CharacterCastPayload, VoiceReferenceOption } from "./ViewerWorkspaceProduction.types";

type CharacterInput = {
  uiId?: string | null;
  speakerKey: string;
  name?: string | null;
  voicePath?: string | null;
};

function createUiId() {
  return `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function slugifySpeakerKey(value: string) {
  const normalized = String(value || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9가-힣ぁ-んァ-ヶ一-龯_-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return normalized || `speaker-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
}

function createNarratorCharacter(): AudiobookCharacter {
  return {
    uiId: createUiId(),
    speakerKey: "narrator",
    name: t("productionCharacterCast.narrator"),
    voicePath: "",
  };
}

function normalizeCharacter(input: CharacterInput, index: number) {
  const speakerKey = input.speakerKey;
  return {
    uiId: String(input.uiId || createUiId()),
    speakerKey,
    name:
      String(input.name || (speakerKey === "narrator" ? t("productionCharacterCast.narrator") : t("productionCharacterCast.character", index))).trim() ||
      t("productionCharacterCast.character", index),
    voicePath: String(input.voicePath || ""),
  } satisfies AudiobookCharacter;
}

export function useProductionCharacterCast(
  bookId: () => string,
  options?: { onSaved?: () => void },
) {
  const voiceReferenceOptions = ref<VoiceReferenceOption[]>([]);
  const audiobookCharacters = ref<AudiobookCharacter[]>([]);
  const speakerLabelCounts = ref<Record<string, number>>({});
  let revision = 0;
  const castReady = ref(false);
  const loadingAudiobookConfig = ref(false);
  const savingAudiobookConfig = ref(false);
  const audiobookMessage = ref("");
  let messageClearTimer: number | null = null;

  function clearMessageTimer() {
    if (messageClearTimer === null) return;
    window.clearTimeout(messageClearTimer);
    messageClearTimer = null;
  }

  function scheduleClearSavedMessage() {
    clearMessageTimer();
    messageClearTimer = window.setTimeout(() => {
      messageClearTimer = null;
      if (audiobookMessage.value === t("productionCharacterCast.saved")) {
        audiobookMessage.value = "";
      }
    }, 1600);
  }

  function buildFallbackCharacters() {
    audiobookCharacters.value = [createNarratorCharacter()];
  }

  async function loadReferenceVoiceOptions() {
    try {
      const payload = await fetchJson<{ items?: VoiceReferenceOption[] }>(
        "/voices/reference-files",
        undefined,
        t("productionCharacterCast.couldNotLoadReferenceVoice"),
      );
      voiceReferenceOptions.value = payload.items ?? [];
    } catch (error) {
      console.error(error);
      voiceReferenceOptions.value = [];
    }
  }

  async function loadSpeakerLabelCounts() {
    const currentBookId = bookId();
    if (!currentBookId) {
      speakerLabelCounts.value = {};
      return;
    }
    const request = revision;
    try {
      const payload = await fetchJson<{ items?: Array<{ speaker?: string }> }>(
        `/books/${encodeURIComponent(currentBookId)}/speaker-labels`,
        undefined,
        t("productionCharacterCast.couldNotLoadSpeakerLabels"),
      );
      if (request !== revision) return;
      const counts: Record<string, number> = {};
      for (const item of payload.items ?? []) {
        const speaker = String(item?.speaker ?? "").trim();
        if (!speaker) continue;
        counts[speaker] = (counts[speaker] ?? 0) + 1;
      }
      speakerLabelCounts.value = counts;
    } catch (error) {
      if (request !== revision) return;
      console.error(error);
      speakerLabelCounts.value = {};
    }
  }

  async function saveAudiobookCharacters() {
    const currentBookId = bookId();
    if (!castReady.value) return;
    const request = revision;

    const items = audiobookCharacters.value.map((character) => ({
      speaker_key: character.speakerKey,
      name: character.name,
      ref_audio: character.voicePath || null,
    }));

    savingAudiobookConfig.value = true;
    audiobookMessage.value = "";
    try {
      await fetchJson(
        `/books/${encodeURIComponent(currentBookId)}/character-cast`,
        {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ items }),
        },
        t("productionCharacterCast.couldNotSaveCastSettings"),
      );
      if (request !== revision) return;
      audiobookMessage.value = t("productionCharacterCast.saved");
      options?.onSaved?.();
    } catch (error) {
      console.error(error);
      if (request === revision) audiobookMessage.value = t("productionCharacterCast.saveFailed");
    } finally {
      if (request === revision) {
        savingAudiobookConfig.value = false;
        scheduleClearSavedMessage();
      }
    }
  }

  async function loadAudiobookCharacters() {
    const currentBookId = bookId();
    const request = ++revision;
    castReady.value = false;
    audiobookCharacters.value = [];
    savingAudiobookConfig.value = false;
    loadingAudiobookConfig.value = Boolean(currentBookId);
    audiobookMessage.value = "";
    if (!currentBookId) return;
    try {
      const payload = await fetchJson<CharacterCastPayload>(
        `/books/${encodeURIComponent(currentBookId)}/character-cast`,
        undefined,
        t("productionCharacterCast.couldNotLoadCastSettings"),
      );
      if (request !== revision) return;
      audiobookCharacters.value = (payload.items ?? []).map((item, index) =>
        normalizeCharacter(
          {
            speakerKey: item.speaker_key,
            name: item.name,
            voicePath: item.ref_audio,
          },
          index,
        ),
      );
      const hasNarrator = audiobookCharacters.value.some((item) => item.speakerKey === "narrator");
      if (!hasNarrator) {
        audiobookCharacters.value.unshift(createNarratorCharacter());
      }
      castReady.value = true;
    } catch (error) {
      if (request !== revision) return;
      console.error(error);
      audiobookMessage.value = t("productionCharacterCast.castLoadFailed");
    } finally {
      if (request === revision) loadingAudiobookConfig.value = false;
    }
  }

  function addCharacter() {
    if (!castReady.value) return;
    const keys = new Set(audiobookCharacters.value.map(item => item.speakerKey));
    let nextIndex = 1;
    while (keys.has(`character-${nextIndex}`)) nextIndex++;
    audiobookCharacters.value = [
      ...audiobookCharacters.value,
      {
        uiId: createUiId(),
        speakerKey: `character-${nextIndex}`,
        name: t("productionCharacterCast.character", nextIndex),
        voicePath: "",
      },
    ];
    void saveAudiobookCharacters();
  }

  function removeCharacter(characterUiId: string) {
    if (!castReady.value) return;
    audiobookCharacters.value = audiobookCharacters.value.filter((character) => character.uiId !== characterUiId);
    if (audiobookCharacters.value.length === 0) {
      buildFallbackCharacters();
    }
    void saveAudiobookCharacters();
  }

  function persistCharacterKey(characterUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    const current = audiobookCharacters.value.find(item => item.uiId === characterUiId);
    if (!current || target.value === current.speakerKey) return;
    const key = slugifySpeakerKey(target.value || current.speakerKey);
    if (audiobookCharacters.value.some(item => item !== current && item.speakerKey === key)) {
      target.value = current.speakerKey;
      audiobookMessage.value = t("productionCharacterCast.keyAlreadyInUse", key);
      return;
    }
    current.speakerKey = key;
    target.value = key;
    void saveAudiobookCharacters();
  }

  function updateCharacterName(characterUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    audiobookCharacters.value = audiobookCharacters.value.map((character) =>
      character.uiId === characterUiId
        ? {
            ...character,
            name: target.value,
          }
        : character,
    );
  }

  function persistCharacterName(characterUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    const currentCharacter = audiobookCharacters.value.find((character) => character.uiId === characterUiId);
    const fallbackName = currentCharacter?.speakerKey === "narrator" ? t("productionCharacterCast.narrator") : t("characterCastSection.cast");
    audiobookCharacters.value = audiobookCharacters.value.map((character) =>
      character.uiId === characterUiId
        ? {
            ...character,
            name: target.value.trim() || fallbackName,
          }
        : character,
    );
    void saveAudiobookCharacters();
  }

  function updateCharacterVoice(characterUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLSelectElement)) return;
    audiobookCharacters.value = audiobookCharacters.value.map((character) =>
      character.uiId === characterUiId
        ? {
            ...character,
            voicePath: target.value,
          }
        : character,
    );
    void saveAudiobookCharacters();
  }

  watch(
    bookId,
    () => {
      void loadAudiobookCharacters();
      void loadSpeakerLabelCounts();
    },
    { immediate: true, flush: "sync" },
  );

  onBeforeUnmount(() => {
    revision++;
    clearMessageTimer();
  });

  return {
    voiceReferenceOptions,
    audiobookCharacters,
    speakerLabelCounts,
    castReady,
    loadingAudiobookConfig,
    savingAudiobookConfig,
    audiobookMessage,
    loadReferenceVoiceOptions,
    loadAudiobookCharacters,
    loadSpeakerLabelCounts,
    addCharacter,
    removeCharacter,
    persistCharacterKey,
    updateCharacterName,
    persistCharacterName,
    updateCharacterVoice,
  };
}
