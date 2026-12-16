import { computed, ref, watchEffect } from "vue";
import en from "./locales/en.json" with { type: "json" };
import ja from "./locales/ja.json" with { type: "json" };
import ko from "./locales/ko.json" with { type: "json" };
import zh from "./locales/zh-CN.json" with { type: "json" };

const messages = { ko, ja, "zh-CN": zh, en };
export const languages = { ko: "한국어", ja: "日本語", "zh-CN": "简体中文", en: "English" };
type Locale = keyof typeof messages;
type Preference = Locale | "system";
const storageKey = "readio.language";

function preference(value: string | null): Preference {
  return Object.hasOwn(messages, value ?? "") ? value as Locale : "system";
}

const selected = ref<Preference>(preference(globalThis.localStorage?.getItem(storageKey) ?? null));
export const language = computed({
  get: () => selected.value,
  set(value: Preference) {
    localStorage.setItem(storageKey, value);
    selected.value = value;
  },
});
export const locale = computed<Locale>(() => {
  if (selected.value !== "system") return selected.value;
  const base = navigator.language.split("-")[0];
  if (base === "zh") return "zh-CN";
  return base === "ko" || base === "ja" ? base : "en";
});

export function bindDocumentLanguage() {
  watchEffect(() => { document.documentElement.lang = locale.value; });
  window.addEventListener("storage", event => {
    if (event.key === storageKey) selected.value = preference(event.newValue);
  });
}

export type UiMessage = { code: keyof typeof en; params?: unknown[] };

export function translateMessage(ui: UiMessage) {
  return t(ui.code, ...(ui.params ?? []));
}

export function t(key: keyof typeof en, ...values: unknown[]): string {
  const template = messages[locale.value][key] ?? en[key];
  return template.replace(/\{(\d+)\}/g, (_, index) => String(values[index]));
}
