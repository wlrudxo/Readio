<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute } from "vue-router";
import { positionConflicts, sharedBookId } from "../../lib/listeningState";
import { usePlaybackStore } from "../../store/playbackStore";
import { useToastStore } from "../../store/toastStore";

const toastStore = useToastStore();
const playback = usePlaybackStore();
const route = useRoute();
// Asked only inside the book it concerns, so the shelf and other books stay usable.
const conflict = computed(() => {
  const entryId = route.name === "viewer" ? String(route.params.bookId ?? "") : "";
  return entryId ? positionConflicts.value.find(item => item.book_id === sharedBookId(entryId)) ?? null : null;
});

const saving = ref(false);

async function choose(keep: "current" | "cloud") {
  if (!conflict.value || saving.value) return;
  saving.value = true;
  try {
    await playback.resolvePositionConflict(conflict.value, keep);
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : "위치를 저장하지 못했습니다." });
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div v-if="conflict" class="fixed inset-0 z-[220] flex items-center justify-center bg-black/45 px-4">
    <div class="w-full max-w-sm rounded-2xl border border-border bg-card p-5 shadow-2xl">
      <h3 class="text-lg font-semibold text-foreground">{{ conflict.kind === "reading" ? "읽기 위치 선택" : "재생 위치 선택" }}</h3>
      <dl class="mt-4 space-y-2 text-sm">
        <div class="flex justify-between gap-4">
          <dt class="font-semibold text-foreground">현재 기기</dt>
          <dd class="tabular-nums text-muted-foreground">{{ conflict.current }}</dd>
        </div>
        <div class="flex justify-between gap-4">
          <dt class="font-semibold text-foreground">클라우드</dt>
          <dd class="tabular-nums text-muted-foreground">{{ conflict.cloud }}</dd>
        </div>
      </dl>
      <div class="mt-5 flex justify-end gap-2">
        <button type="button" :disabled="saving" class="rounded-md border border-border px-4 py-2 text-sm text-soft-foreground transition-colors hover:bg-muted/60" @click="choose('current')">
          현재 기기 유지
        </button>
        <button type="button" :disabled="saving" class="rounded-md bg-foreground px-4 py-2 text-sm font-medium text-background transition-colors hover:bg-foreground/90" @click="choose('cloud')">
          클라우드 위치로
        </button>
      </div>
    </div>
  </div>
</template>
