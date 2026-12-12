<script setup lang="ts">
import { ChevronDown } from "lucide-vue-next";

defineProps<{ title: string; summary?: string; collapsed: boolean }>();
const emit = defineEmits<{ toggle: [] }>();
</script>

<template>
  <section class="rounded-xl border border-border/60 bg-card/75">
    <div class="flex items-center gap-2 px-4 py-3">
      <button type="button" class="flex min-w-0 flex-1 items-center gap-2 text-left" @click="emit('toggle')">
        <ChevronDown :size="15" class="shrink-0 text-faint-foreground transition-transform" :class="collapsed ? '-rotate-90' : ''" />
        <span class="shrink-0 text-sm font-semibold text-foreground">{{ title }}</span>
        <span v-if="summary" class="min-w-0 truncate text-xs text-faint-foreground">{{ summary }}</span>
      </button>
      <div v-if="!collapsed && $slots.actions" class="flex shrink-0 items-center gap-1">
        <slot name="actions" />
      </div>
    </div>
    <slot name="persistent" />
    <div v-if="!collapsed" class="space-y-3 border-t border-border/50 px-4 py-3">
      <slot />
    </div>
  </section>
</template>
