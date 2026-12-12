<script setup lang="ts">
// One setting: label (and an optional one-line hint) on the left, its control on the right.
defineProps<{ label: string; hint?: string; tone?: "danger" }>();
</script>

<template>
  <div class="flex min-h-12 flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2.5">
    <div class="min-w-0 flex-1">
      <p class="text-sm font-medium" :class="tone === 'danger' ? 'text-destructive' : 'text-foreground'">{{ label }}</p>
      <p v-if="hint" class="mt-0.5 text-xs leading-5 text-muted-foreground">{{ hint }}</p>
      <slot name="below" />
    </div>
    <div class="flex shrink-0 flex-wrap items-center justify-end gap-2">
      <slot />
    </div>
  </div>
</template>
