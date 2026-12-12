<script setup lang="ts">
import AppHeader from "./AppHeader.vue";
import SidebarNav from "./SidebarNav.vue";
import { storeToRefs } from "pinia";
import { useUiStore } from "../../store/uiStore";

const uiStore = useUiStore();
const { isSidebarCollapsed } = storeToRefs(uiStore);
</script>

<template>
  <div
    class="grid h-screen grid-rows-[auto_1fr] bg-shell text-foreground transition-[grid-template-columns] duration-300 ease-in-out"
    :style="{
      gridTemplateColumns: isSidebarCollapsed ? '5.5rem 1fr' : '11.5rem 1fr',
    }"
  >
    <AppHeader class="col-span-2" />
    <SidebarNav class="row-start-2" />
    <main class="row-start-2 col-start-2 overflow-y-auto bg-background p-5">
      <RouterView />
    </main>
  </div>
</template>
