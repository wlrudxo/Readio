import { t } from "../../i18n";
import { ref } from "vue";
import { fetchJson } from "../../lib/api";
import { useToastStore } from "../../store/toastStore";
import type { PhraseItem, PhraseConfig } from "./voiceTestTypes";

export function useVoiceTestPhrases() {
  const toastStore = useToastStore();
  const phraseItems = ref<PhraseItem[]>([]);
  const loadingPhrases = ref(false);
  const savingPhrases = ref(false);
  const newPhraseText = ref("");
  const newPhraseNote = ref("");
  const newPhraseInputEl = ref<HTMLInputElement | null>(null);
  const phraseModalOpen = ref(false);
  let phraseSaveRevision = 0;
  let phraseSaveChain = Promise.resolve();

  function generateId() {
    return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  }

  async function putPhraseConfig(items: PhraseItem[]) {
    return fetchJson<PhraseConfig>(
      "/voices/test-phrases",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items }),
      },
      t("voiceTestPhrases.couldNotSavePhrases"),
    );
  }

  async function loadPhrases() {
    loadingPhrases.value = true;
    try {
      const payload = await fetchJson<PhraseConfig>(
        "/voices/test-phrases",
        undefined,
        t("voiceTestPhrases.couldNotLoadPhraseSettings"),
      );
      phraseItems.value = payload.items;
    } catch (error) {
      phraseItems.value = [];
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? error.message : t("voiceTestPhrases.couldNotLoadPhraseSettings"),
        durationMs: 4200,
      });
    } finally {
      loadingPhrases.value = false;
    }
  }

  function savePhrases() {
    const revision = ++phraseSaveRevision;
    const snapshot = phraseItems.value.map((phrase) => ({ ...phrase }));
    savingPhrases.value = true;
    phraseSaveChain = phraseSaveChain.then(async () => {
      try {
        const payload = await putPhraseConfig(snapshot);
        if (revision === phraseSaveRevision) phraseItems.value = payload.items;
      } catch (error) {
        toastStore.pushToast({
          type: "error",
          message: error instanceof Error ? error.message : t("voiceTestPhrases.couldNotSavePhrases"),
          durationMs: 3600,
        });
      } finally {
        if (revision === phraseSaveRevision) savingPhrases.value = false;
      }
    });
  }

  function addPhrase() {
    const text = newPhraseText.value.trim();
    if (!text) return;
    phraseItems.value.push({ id: generateId(), text, note: newPhraseNote.value.trim(), enabled: true });
    newPhraseText.value = "";
    newPhraseNote.value = "";
    savePhrases();
    newPhraseInputEl.value?.focus();
  }

  function removePhrase(id: string) {
    phraseItems.value = phraseItems.value.filter((p) => p.id !== id);
    savePhrases();
  }

  function setPhraseEnabled(id: string, enabled: boolean) {
    const item = phraseItems.value.find((p) => p.id === id);
    if (item) { item.enabled = enabled; savePhrases(); }
  }

  function setPhraseText(id: string, text: string) {
    const item = phraseItems.value.find((p) => p.id === id);
    if (item) { item.text = text; savePhrases(); }
  }

  function setPhraseNote(id: string, note: string) {
    const item = phraseItems.value.find((p) => p.id === id);
    if (item) { item.note = note; savePhrases(); }
  }

  function selectAllPhrases() {
    phraseItems.value.forEach((p) => { p.enabled = true; });
    savePhrases();
  }

  function deselectAllPhrases() {
    phraseItems.value.forEach((p) => { p.enabled = false; });
    savePhrases();
  }


  return {


    phraseItems,


    loadingPhrases,


    savingPhrases,


    newPhraseText,


    newPhraseNote,


    newPhraseInputEl,


    phraseModalOpen,


    loadPhrases,


    addPhrase,


    removePhrase,


    setPhraseEnabled,


    setPhraseText,


    setPhraseNote,


    selectAllPhrases,


    deselectAllPhrases,


  };
}
