import { ref, watch } from "vue";
import { defineStore } from "pinia";

const SIDEBAR_COLLAPSED_KEY = "ai-audiobookmaker.sidebar-collapsed";
const APP_THEME_KEY = "ai-audiobookmaker.app-theme";

export const APP_THEMES = [
  { id: "paper", label: "종이와 잉크", description: "생지 종이와 먹색 글자, 쪽빛 강조" },
  { id: "classic", label: "기본", description: "기존 보라 계열" },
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
