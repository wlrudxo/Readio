<script setup lang="ts">
import { t } from "../../i18n";
import { onBeforeUnmount, onMounted } from "vue";
import { X } from "lucide-vue-next";

export type HelpDialogSectionItem = {
  label: string;
  description: string;
};

export type HelpDialogSection = {
  title: string;
  items: HelpDialogSectionItem[];
};

const props = defineProps<{
  open: boolean;
  title: string;
  sections: HelpDialogSection[];
}>();

const emit = defineEmits<{
  close: [];
}>();

function handleKeydown(event: KeyboardEvent) {
  if (event.key === "Escape" && props.open) {
    emit("close");
  }
}

onMounted(() => {
  window.addEventListener("keydown", handleKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleKeydown);
});
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/45 px-4 py-8"
      @click.self="emit('close')"
    >
      <section class="flex max-h-[min(85vh,48rem)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border/70 bg-card shadow-2xl">
        <header class="flex items-center justify-between border-b border-border/60 px-6 py-4">
          <h4 class="text-lg font-semibold text-foreground">{{ title }}</h4>
          <button
            type="button"
            class="flex size-9 items-center justify-center rounded-full border border-border/60 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            :aria-label="t('helpDialog.closeHelp')"
            @click="emit('close')"
          >
            <X :size="16" />
          </button>
        </header>

        <div class="overflow-y-auto px-6 py-5">
          <div class="space-y-6">
            <section
              v-for="section in sections"
              :key="section.title"
              class="space-y-3"
            >
              <h5 class="text-sm font-semibold text-foreground">{{ section.title }}</h5>
              <div class="overflow-hidden rounded-xl border border-border/60">
                <div
                  v-for="item in section.items"
                  :key="`${section.title}-${item.label}`"
                  class="grid gap-2 border-b border-border/60 bg-background/60 px-4 py-3 last:border-b-0 md:grid-cols-[180px_minmax(0,1fr)]"
                >
                  <p class="text-sm font-medium text-foreground">{{ item.label }}</p>
                  <p class="text-sm leading-6 text-muted-foreground">{{ item.description }}</p>
                </div>
              </div>
            </section>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>
