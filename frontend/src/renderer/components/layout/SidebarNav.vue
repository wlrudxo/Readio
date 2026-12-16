<script setup lang="ts">
import { t } from "../../i18n";
import {
  ChevronLeft,
  FolderOpen,
  AudioLines,
  Settings2,
} from "lucide-vue-next";
import { storeToRefs } from "pinia";
import { useRoute, type RouteLocationRaw } from "vue-router";
import type { Component } from "vue";
import { useUiStore } from "../../store/uiStore";
import { LIBRARY_SECTIONS, librarySectionForTab } from "../../lib/librarySections";

const uiStore = useUiStore();
const { isSidebarCollapsed } = storeToRefs(uiStore);
const { toggleSidebar } = uiStore;
const route = useRoute();

type ChildNavItem = {
  to: RouteLocationRaw;
  path: string;
  tab: string;
  label: string;
  description?: string;
};

type NavItem = {
  to: string;
  label: string;
  icon: Component;
  children?: ChildNavItem[];
};

const navItems: NavItem[] = [
  {
    to: "/library", get label() { return t("sidebarNav.library"); }, icon: FolderOpen,
    children: LIBRARY_SECTIONS.map((section) => ({
      to: { path: "/library", query: { tab: section.key } },
      path: "/library", tab: section.key, get label() { return section.label; }, get description() { return section.description; },
    })),
  },
  {
    to: "/voice-library",
    get label() { return t("sidebarNav.voices"); },
    icon: AudioLines,
    children: [
      { to: { path: "/voice-library" }, path: "/voice-library", tab: "library", get label() { return t("sidebarNav.library"); } },
      { to: { path: "/voice-library", query: { tab: "test" } }, path: "/voice-library", tab: "test", get label() { return t("sidebarNav.production"); } },
    ],
  },
  {
    to: "/settings",
    get label() { return t("sidebarNav.settings"); },
    icon: Settings2,
    children: [
      { to: { path: "/settings", query: { tab: "app" } }, path: "/settings", tab: "app", get label() { return t("sidebarNav.app"); } },
      { to: { path: "/settings", query: { tab: "tts" } }, path: "/settings", tab: "tts", label: "TTS" },
      { to: { path: "/settings", query: { tab: "voice" } }, path: "/settings", tab: "voice", get label() { return t("sidebarNav.voices"); } },
    ],
  },
];

function isTopLevelActive(item: NavItem) {
  return route.path === item.to;
}

function activeTabForPath(path: string) {
  const rawTab = typeof route.query.tab === "string" ? route.query.tab : "";
  if (path === "/library") return librarySectionForTab(rawTab).key;
  if (path === "/voice-library") return rawTab === "test" ? "test" : "library";
  if (path === "/settings") return ["tts", "voice"].includes(rawTab) ? rawTab : "app";
  return "";
}

function isChildActive(item: ChildNavItem) {
  return route.path === item.path && activeTabForPath(item.path) === item.tab;
}
</script>

<template>
  <aside
    class="app-drag-region flex flex-col border-r border-border/70 bg-muted px-3 py-4 transition-all duration-300 ease-in-out"
    :class="isSidebarCollapsed ? 'items-center' : ''"
  >
    <nav class="flex flex-1 flex-col gap-2">
      <div v-for="item in navItems" :key="item.to">
        <RouterLink
          :to="item.to"
          class="flex items-center gap-3 rounded-md px-3 py-2.5 text-sm font-medium text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground"
          :class="[
            isSidebarCollapsed ? 'h-14 w-14 justify-center px-0' : '',
            isTopLevelActive(item) ? 'bg-accent text-accent-foreground' : '',
          ]"
        >
          <component :is="item.icon" :size="18" />
          <span v-if="!isSidebarCollapsed">{{ item.label }}</span>
        </RouterLink>

        <div
          v-if="!isSidebarCollapsed && item.children?.length && isTopLevelActive(item)"
          class="ml-5 mt-1 flex flex-col gap-1 border-l border-border/80 pl-2"
        >
          <RouterLink
            v-for="child in item.children"
            :key="child.tab"
            :to="child.to"
            :title="child.description"
            class="rounded-md px-3 py-2 text-xs font-semibold text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground"
            :class="isChildActive(child) ? 'bg-background text-foreground shadow-sm' : ''"
          >
            {{ child.label }}
          </RouterLink>
        </div>
      </div>
    </nav>

    <div class="mt-auto flex flex-col gap-2">
      <button
        type="button"
        class="flex items-center gap-3 rounded-md border border-border/70 bg-background/90 px-3 py-3 text-sm font-medium text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
        :class="isSidebarCollapsed ? 'h-14 w-14 justify-center px-0' : 'h-14 w-full justify-center px-0'"
        @click="toggleSidebar"
      >
        <ChevronLeft
          :size="18"
          class="transition-transform duration-300"
          :class="isSidebarCollapsed ? 'rotate-180' : ''"
        />
      </button>
    </div>
  </aside>
</template>
