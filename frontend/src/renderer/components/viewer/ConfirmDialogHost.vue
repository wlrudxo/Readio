<script setup lang="ts">
import { t } from "../../i18n";
import { storeToRefs } from "pinia";
import { onMounted, onUnmounted } from "vue";
import { useConfirmStore } from "../../store/confirmStore";

const confirmStore = useConfirmStore();
const { activeConfirm } = storeToRefs(confirmStore);

function handleWindowKeydown(event: KeyboardEvent) {
  if (event.key !== "Escape" || !activeConfirm.value) return;
  confirmStore.cancel();
}

onMounted(() => {
  window.addEventListener("keydown", handleWindowKeydown);
});

onUnmounted(() => {
  window.removeEventListener("keydown", handleWindowKeydown);
});
</script>

<template>
  <div
    v-if="activeConfirm"
    class="fixed inset-0 z-[220] flex items-center justify-center bg-black/45 px-4"
    @click.self="confirmStore.cancel()"
  >
    <div class="w-full max-w-md rounded-2xl border border-border bg-card p-5 shadow-2xl">
      <p
        class="text-xs font-semibold uppercase tracking-[0.2em]"
        :class="{
          'text-faint-foreground': activeConfirm.tone === 'default' || !activeConfirm.tone,
          'text-warning': activeConfirm.tone === 'warning',
          'text-destructive': activeConfirm.tone === 'danger',
        }"
      >
        {{ activeConfirm.tone === "danger" ? t("app.warning") : t("app.confirm") }}
      </p>
      <h3 class="mt-1 text-lg font-semibold text-foreground">
        {{ activeConfirm.title }}
      </h3>

      <p
        v-if="activeConfirm.message"
        class="mt-2 whitespace-pre-wrap text-sm text-soft-foreground"
      >
        {{ activeConfirm.message }}
      </p>

      <div
        v-if="activeConfirm.details?.length"
        class="mt-4 max-h-64 overflow-y-auto rounded-xl bg-muted/60 px-4 py-3"
      >
        <p
          v-for="(detail, index) in activeConfirm.details"
          :key="`${activeConfirm.id}-${index}`"
          class="text-sm text-soft-foreground"
        >
          {{ detail }}
        </p>
      </div>

      <div class="mt-5 flex justify-end gap-2">
        <button
          type="button"
          class="rounded-md border border-border px-4 py-2 text-sm text-soft-foreground transition-colors hover:bg-muted/60"
          @click="confirmStore.cancel()"
        >
          {{ activeConfirm.cancelText || t("libraryBookNotes.cancel") }}
        </button>
        <button
          type="button"
          class="rounded-md px-4 py-2 text-sm font-medium transition-colors"
          :class="{
            'bg-foreground text-background hover:bg-foreground/90': activeConfirm.tone === 'default' || !activeConfirm.tone,
            'bg-warning text-warning-foreground hover:bg-warning/90': activeConfirm.tone === 'warning',
            'bg-destructive text-destructive-foreground hover:bg-destructive/90': activeConfirm.tone === 'danger',
          }"
          @click="confirmStore.confirm()"
        >
          {{ activeConfirm.confirmText || t("confirmDialogHost.ok") }}
        </button>
      </div>
    </div>
  </div>
</template>
