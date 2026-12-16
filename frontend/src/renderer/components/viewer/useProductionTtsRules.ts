import { t } from "../../i18n";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { fetchJson } from "../../lib/api";
import type {
  TtsRuleItem,
  TtsRuleMode,
  TtsRulesPayload,
  TtsRulesPreviewPayload,
  TtsRuleScope,
} from "./ViewerWorkspaceProduction.types";

// Combined PUTs also replace global rules. Serialize them across production tab mounts.
let lastSave: { bookId: string; done: Promise<boolean> } | null = null;

export async function waitForTtsRulesSave(bookId: string) {
  while (lastSave) {
    const current = lastSave;
    const saved = await current.done;
    if (current === lastSave) return saved || current.bookId !== bookId;
  }
  return true;
}

type RawTtsRuleItem = NonNullable<TtsRulesPayload["items"]>[number];

function createUiId() {
  return `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function createTtsRule(mode: TtsRuleMode = "literal"): TtsRuleItem {
  return {
    uiId: createUiId(),
    id: crypto.randomUUID(),
    scope: "project",
    mode,
    pattern: "",
    replace: "",
    pauseMs: mode === "skip" ? 1200 : null,
    enabled: true,
  };
}

function normalizeTtsRule(item: RawTtsRuleItem | null | undefined): TtsRuleItem | null {
  if (!item) return null;
  const mode = item.mode === "regex" || item.mode === "skip" ? item.mode : "literal";
  const scope = item.scope === "global" ? "global" : "project";
  return {
    uiId: createUiId(),
    id: item.id || null,
    scope,
    mode,
    pattern: String(item.pattern || ""),
    replace: String(item.replace || ""),
    pauseMs: item.pause_ms ?? (mode === "skip" ? 1200 : null),
    enabled: item.enabled !== false,
  };
}

export function useProductionTtsRules(
  bookId: () => string,
  options?: { onSaved?: () => void },
) {
  const ttsRules = ref<TtsRuleItem[]>([]);
  let revision = 0;
  const rulesReady = ref(false);
  const loadingTtsRules = ref(false);
  const savingTtsRules = ref(false);
  const ttsRulesMessage = ref("");
  const ttsRulesPreviewInput = ref("");
  const ttsRulesPreviewResult = ref<TtsRulesPreviewPayload | null>(null);
  const previewingTtsRules = ref(false);
  let messageClearTimer: number | null = null;

  const projectTtsRules = computed(() => ttsRules.value.filter((rule) => rule.scope === "project"));
  const globalTtsRules = computed(() => ttsRules.value.filter((rule) => rule.scope === "global"));

  function clearMessageTimer() {
    if (messageClearTimer === null) return;
    window.clearTimeout(messageClearTimer);
    messageClearTimer = null;
  }

  function scheduleClearSavedMessage() {
    clearMessageTimer();
    messageClearTimer = window.setTimeout(() => {
      messageClearTimer = null;
      if (ttsRulesMessage.value === t("productionCharacterCast.saved")) {
        ttsRulesMessage.value = "";
      }
    }, 1600);
  }

  async function loadTtsRules() {
    const currentBookId = bookId();
    const request = ++revision;
    rulesReady.value = false;
    ttsRules.value = [];
    ttsRulesPreviewResult.value = null;
    previewingTtsRules.value = false;
    savingTtsRules.value = false;
    loadingTtsRules.value = Boolean(currentBookId);
    ttsRulesMessage.value = "";
    if (!currentBookId) return;
    try {
      if (lastSave) await waitForTtsRulesSave(currentBookId);
      if (request !== revision) return;
      const payload = await fetchJson<TtsRulesPayload>(
        `/books/${encodeURIComponent(currentBookId)}/tts-rules/combined`,
        undefined,
        t("productionTtsRules.readingRulesLoadFailed"),
      );
      if (request !== revision) return;
      ttsRules.value = (payload.items ?? [])
        .map((item) => normalizeTtsRule(item))
        .filter((item): item is TtsRuleItem => Boolean(item));
      if (lastSave?.bookId === currentBookId) lastSave = null;
      rulesReady.value = true;
    } catch (error) {
      if (request !== revision) return;
      console.error(error);
      ttsRulesMessage.value = t("productionTtsRules.readingRulesLoadFailed");
    } finally {
      if (request === revision) loadingTtsRules.value = false;
    }
  }

  async function saveTtsRules() {
    if (!rulesReady.value) return;
    const currentBookId = bookId();
    const request = revision;
    const items = ttsRules.value
      .filter((item) => item.pattern.trim().length > 0)
      .map((item) => ({
        id: item.id,
        scope: item.scope,
        mode: item.mode,
        pattern: item.pattern,
        replace: item.mode === "skip" ? "" : item.replace,
        pause_ms: item.mode === "skip" ? (item.pauseMs ?? 1200) : null,
        enabled: item.enabled,
      }));
    savingTtsRules.value = true;
    ttsRulesMessage.value = "";
    ttsRulesPreviewResult.value = null;
    const previous = lastSave?.done;
    let failure = "";
    const done = (async () => {
      if (previous) await previous;
      try {
        await fetchJson(
          `/books/${encodeURIComponent(currentBookId)}/tts-rules/combined`,
          {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ items }),
          },
          t("rules.save"),
        );
        return true;
      } catch (error) {
        console.error(error);
        failure = error instanceof Error ? error.message : String(error);
        return false;
      }
    })();
    lastSave = { bookId: currentBookId, done };
    const saved = await done;
    if (request !== revision || lastSave?.done !== done) return;
    savingTtsRules.value = false;
    ttsRulesMessage.value = saved ? t("productionCharacterCast.saved") : t("productionTtsRules.saveFailed", failure);
    if (saved) {
      scheduleClearSavedMessage();
      options?.onSaved?.();
    }
  }

  async function previewTtsRules() {
    const currentBookId = bookId();
    if (!rulesReady.value) return null;
    const request = revision;
    if (!await waitForTtsRulesSave(currentBookId) || request !== revision) return null;
    previewingTtsRules.value = true;
    try {
      const payload = await fetchJson<TtsRulesPreviewPayload>(
        `/books/${encodeURIComponent(currentBookId)}/tts-rules/preview`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            text: ttsRulesPreviewInput.value,
          }),
        },
        t("rules.preview"),
      );
      if (request !== revision) return null;
      ttsRulesPreviewResult.value = payload;
      return payload;
    } catch (error) {
      console.error(error);
      if (request === revision) ttsRulesPreviewResult.value = null;
      return null;
    } finally {
      if (request === revision) previewingTtsRules.value = false;
    }
  }

  function addTtsRule(scope: TtsRuleScope, mode: TtsRuleMode) {
    if (!rulesReady.value) return;
    const nextRule = {
      ...createTtsRule(mode),
      scope,
    } satisfies TtsRuleItem;
    ttsRules.value = [nextRule, ...ttsRules.value];
  }

  function removeTtsRule(ruleUiId: string) {
    ttsRules.value = ttsRules.value.filter((rule) => rule.uiId !== ruleUiId);
    void saveTtsRules();
  }

  function findRule(ruleUiId: string) {
    return ttsRules.value.find((rule) => rule.uiId === ruleUiId) ?? null;
  }

  function updateTtsRuleMode(ruleUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLSelectElement)) return;
    const nextMode: TtsRuleMode =
      target.value === "regex" || target.value === "skip" ? target.value : "literal";
    const rule = findRule(ruleUiId);
    if (!rule) return;
    rule.mode = nextMode;
    rule.replace = nextMode === "skip" ? "" : rule.replace;
    rule.pauseMs = nextMode === "skip" ? (rule.pauseMs ?? 1200) : null;
    void saveTtsRules();
  }

  function updateTtsRulePattern(ruleUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    const rule = findRule(ruleUiId);
    if (!rule) return;
    rule.pattern = target.value;
  }

  function updateTtsRuleReplace(ruleUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    const rule = findRule(ruleUiId);
    if (!rule) return;
    rule.replace = target.value;
  }

  function updateTtsRulePause(ruleUiId: string, event: Event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) return;
    const rule = findRule(ruleUiId);
    if (!rule) return;
    rule.pauseMs = target.value ? Number(target.value) : 1200;
  }

  function updateTtsRulesPreviewInput(value: string) {
    ttsRulesPreviewInput.value = value;
  }

  watch(
    bookId,
    () => {
      void loadTtsRules();
    },
    { immediate: true, flush: "sync" },
  );

  onBeforeUnmount(() => {
    revision++;
    clearMessageTimer();
  });

  return {
    ttsRules,
    rulesReady,
    loadingTtsRules,
    savingTtsRules,
    ttsRulesMessage,
    ttsRulesPreviewInput,
    ttsRulesPreviewResult,
    previewingTtsRules,
    projectTtsRules,
    globalTtsRules,
    loadTtsRules,
    previewTtsRules,
    addTtsRule,
    removeTtsRule,
    updateTtsRuleMode,
    updateTtsRulePattern,
    persistTtsRulePattern: saveTtsRules,
    updateTtsRuleReplace,
    persistTtsRuleReplace: saveTtsRules,
    updateTtsRulePause,
    persistTtsRulePause: saveTtsRules,
    updateTtsRulesPreviewInput,
  };
}
