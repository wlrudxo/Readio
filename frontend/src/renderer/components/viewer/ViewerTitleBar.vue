<script setup lang="ts">
import { t } from "../../i18n";
import {
  ArrowLeft,
  Minus,
  PanelLeft,
  PanelRight,
  RotateCw,
  Square,
  X,
} from "lucide-vue-next";
import ListeningSyncButton from "../layout/ListeningSyncButton.vue";
import { hasElectron, invokeElectron } from "../../lib/electronBridge";

defineProps<{
  title: string;
  canProduce: boolean;
  author?: string | null;
  leftSidebarOpen: boolean;
  rightSidebarOpen: boolean;
}>();

const emit = defineEmits<{
  "toggle-left": [];
  "toggle-right": [];
}>();

function reloadViewer() {
  window.location.reload();
}
</script>

<template>
  <header
    class="app-drag-region flex h-10 shrink-0 items-center justify-between border-b border-border/60 bg-sidebar px-2"
  >
    <div class="flex items-center gap-1.5">
      <RouterLink
        :to="{ path: '/library', query: { tab: canProduce ? 'studio' : 'audiobooks' } }"
        :aria-label="t('titleBar.backToLibrary')"
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
      >
        <ArrowLeft :size="15" />
      </RouterLink>

      <div class="flex items-center gap-2 pl-0.5">
        <span class="max-w-[280px] truncate text-[13px] font-semibold text-soft-foreground">
          {{ title }}
        </span>
        <span v-if="author" class="hidden text-[12px] text-faint-foreground sm:block">
          — {{ author }}
        </span>
      </div>
    </div>

    <div class="flex items-center gap-1">
      <ListeningSyncButton />
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
        :title="t('titleBar.refreshReader')"
        style="-webkit-app-region: no-drag"
        @click="reloadViewer"
      >
        <RotateCw :size="15" />
      </button>
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
        :class="leftSidebarOpen ? 'bg-card/40' : ''"
        :title="t('titleBar.toggleContents')"
        style="-webkit-app-region: no-drag"
        @click="emit('toggle-left')"
      >
        <PanelLeft :size="15" />
      </button>
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
        :class="rightSidebarOpen ? 'bg-card/40' : ''"
        :title="t('titleBar.toggleReaderPanel')"
        style="-webkit-app-region: no-drag"
        @click="emit('toggle-right')"
      >
        <PanelRight :size="15" />
      </button>

      <div v-if="hasElectron" class="ml-1 flex items-center gap-0.5" style="-webkit-app-region: no-drag">
        <button
          class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
          @click="invokeElectron('window:minimize')"
        >
          <Minus :size="13" />
        </button>
        <button
          class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-card/70 hover:text-foreground"
          @click="invokeElectron('window:maximize-toggle')"
        >
          <Square :size="13" />
        </button>
        <button
          class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive hover:text-destructive-foreground"
          @click="invokeElectron('window:close')"
        >
          <X :size="13" />
        </button>
      </div>
    </div>
  </header>
</template>
