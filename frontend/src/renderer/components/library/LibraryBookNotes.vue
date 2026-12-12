<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { fetchJson } from "../../lib/api";

const props = defineProps<{ bookId: string; editable: boolean }>();
const endpoint = `/books/${encodeURIComponent(props.bookId)}/notes`;
const notes = ref<string | null>(null);
const draft = ref<string | null>(null);
const saving = ref(false);
const errorMessage = ref("");

onMounted(async () => {
  try {
    notes.value = (await fetchJson<{ text: string }>(endpoint)).text;
  } catch (error) {
    errorMessage.value = `노트를 불러오지 못했습니다. ${error instanceof Error ? error.message : error}`;
  }
});

async function save() {
  saving.value = true;
  errorMessage.value = "";
  try {
    const result = await fetchJson<{ text: string }>(endpoint, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: draft.value }),
    });
    notes.value = result.text;
    draft.value = null;
  } catch (error) {
    errorMessage.value = `노트를 저장하지 못했습니다. ${error instanceof Error ? error.message : error}`;
  } finally {
    saving.value = false;
  }
}

const lines = computed(() => {
  const result = [];
  let gap = false;
  for (const line of (notes.value ?? "").split(/\r\n?|\n/)) {
    if (!line.trim()) {
      gap = true;
      continue;
    }
    const tag = line.startsWith("# ") ? "h5" : line.startsWith("## ") ? "h6" : "p";
    const text = tag === "p" ? line.replace(/^- /, "• ") : line.slice(line.indexOf(" ") + 1);
    const parts = text.split(/(?<!\*)\*\*(?!\*)(.+?)(?<!\*)\*\*(?!\*)/g);
    result.push({ tag, gap, parts });
    gap = false;
  }
  return result;
});
</script>

<template>
  <section class="mt-4 border-y border-border/60 py-3 text-sm text-foreground">
    <div class="flex items-center gap-2 text-xs">
      <h4 class="mr-auto text-sm font-semibold">노트</h4>
      <template v-if="editable && notes !== null">
        <button v-if="draft === null" class="rounded-md bg-muted px-3 py-1.5" @click="draft = notes">편집</button>
        <template v-else>
          <button class="px-2 py-1.5" :disabled="saving" @click="draft = null; errorMessage = ''">취소</button>
          <button class="rounded-md bg-primary px-3 py-1.5 text-primary-foreground disabled:opacity-50"
            :disabled="saving || draft === notes" @click="save">
            {{ saving ? "저장 중…" : "저장" }}
          </button>
        </template>
      </template>
    </div>
    <p v-if="errorMessage" role="alert" class="mt-2 break-words text-xs text-destructive">{{ errorMessage }}</p>
    <textarea v-if="draft !== null" v-model="draft" aria-label="노트" rows="8" :disabled="saving"
      class="mt-2 w-full resize-y rounded-md border border-border bg-card p-2 leading-6 focus:border-primary"
      placeholder="# 제목, ## 소제목, - 목록, **굵게**" @keydown.stop />
    <p v-else-if="notes === null && !errorMessage" class="mt-2 text-muted-foreground">불러오는 중…</p>
    <p v-else-if="notes !== null && !lines.length" class="mt-2 text-muted-foreground">노트가 없습니다.</p>
    <div v-else class="mt-2 select-text whitespace-pre-wrap break-words leading-6">
      <component :is="line.tag" v-for="(line, index) in lines" :key="index"
        :class="{ 'mt-3': line.gap, 'text-lg font-bold': line.tag === 'h5', 'text-base font-semibold': line.tag === 'h6' }">
        <template v-for="(part, i) in line.parts" :key="i">
          <strong v-if="i % 2">{{ part }}</strong>
          <template v-else>{{ part }}</template>
        </template>
      </component>
    </div>
  </section>
</template>
