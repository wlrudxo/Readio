import { t } from "../i18n";
import { ref, watch } from "vue";
import { defineStore } from "pinia";

const SIDEBAR_COLLAPSED_KEY = "ai-audiobookmaker.sidebar-collapsed";
const APP_THEME_KEY = "ai-audiobookmaker.app-theme";

export const APP_THEMES = [
  { id: "paper", get label() { return t("ui.paperAndInk"); }, get description() { return t("ui.naturalPaperInkTextAndIndigo"); } },
  { id: "classic", get label() { return t("ui.default"); }, get description() { return t("ui.classicPurple"); } },
] as const;

export type AppTheme = (typeof APP_THEMES)[number]["id"];

function readInitialSidebarState() {
  try {
    return JSON.parse(window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) || "false") === true;
  } catch {
    return false;
  }
}

function readStoredTheme(): AppTheme {
  const stored = window.localStorage.getItem(APP_THEME_KEY);
  return APP_THEMES.find((theme) => theme.id === stored)?.id ?? "paper";
}

export const useUiStore = defineStore("ui", () => {
  const isSidebarCollapsed = ref(readInitialSidebarState());
  const appTheme = ref<AppTheme>(readStoredTheme());

  function toggleSidebar() {
    isSidebarCollapsed.value = !isSidebarCollapsed.value;
  }

  function setAppTheme(theme: AppTheme) {
    appTheme.value = theme;
  }

  watch(isSidebarCollapsed, (value) => {
    window.localStorage.setItem(SIDEBAR_COLLAPSED_KEY, JSON.stringify(value));
  });

  watch(
    appTheme,
    (theme) => {
      document.documentElement.dataset.theme = theme;
      window.localStorage.setItem(APP_THEME_KEY, theme);
    },
    { immediate: true },
  );

  // Keep other windows (e.g. the compact player) on the same theme.
  window.addEventListener("storage", (event) => {
    if (event.key === APP_THEME_KEY) appTheme.value = readStoredTheme();
  });

  return {
    isSidebarCollapsed,
    appTheme,
    toggleSidebar,
    setAppTheme,
  };
});
