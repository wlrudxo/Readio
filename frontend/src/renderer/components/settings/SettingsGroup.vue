<script setup lang="ts">
// A titled card whose children are SettingsRow lines separated by dividers.
defineProps<{ title: string }>();
</script>

<template>
  <section>
    <div class="mb-1.5 flex min-h-7 items-center justify-between gap-3 px-1">
      <h4 class="text-xs font-semibold text-muted-foreground">{{ title }}</h4>
      <slot name="actions" />
    </div>
    <div class="divide-y divide-border/60 overflow-hidden rounded-xl border border-border/70 bg-card shadow-xs">
      <slot />
    </div>
  </section>
</template>
