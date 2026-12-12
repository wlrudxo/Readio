<script setup lang="ts">
import { Minus, Square, X } from "lucide-vue-next";
import { invokeElectron } from "../../lib/electronBridge";
</script>

<template>
  <header
    class="app-drag-region flex h-10 items-center justify-between border-b border-border/70 bg-muted px-3"
  >
    <div class="flex items-center gap-2.5">
      <h1 class="text-[13px] font-semibold leading-none text-foreground/90">
        Readio Studio
      </h1>
    </div>

    <div class="flex items-center gap-1">
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground"
        @click="invokeElectron('window:minimize')"
      >
        <Minus :size="14" />
      </button>
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-background/80 hover:text-foreground"
        @click="invokeElectron('window:maximize-toggle')"
      >
        <Square :size="14" />
      </button>
      <button
        class="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive hover:text-destructive-foreground"
        @click="invokeElectron('window:close')"
      >
        <X :size="14" />
      </button>
    </div>
  </header>
</template>
