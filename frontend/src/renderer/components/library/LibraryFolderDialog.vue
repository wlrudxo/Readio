<script setup lang="ts">
import { t } from "../../i18n";
import { Folder, FolderPlus } from "lucide-vue-next";
import { nextTick, onMounted, ref } from "vue";

import type { LibraryFolder } from "../../store/libraryStore";

// "move": pick a folder (or create one) for `bookCount` books. "rename": edit `initialName`.
const props = defineProps<{
  mode: "move" | "rename";
  folders: LibraryFolder[];
  bookCount: number;
  currentFolderId: string | null;
  initialName?: string;
}>();
const emit = defineEmits<{ pick: [folderId: string]; create: [name: string]; rename: [name: string]; close: [] }>();

const name = ref(props.initialName ?? "");
const nameInput = ref<HTMLInputElement | null>(null);

function submitName() {
  const trimmed = name.value.trim();
  if (!trimmed) return;
  if (props.mode === "rename") emit("rename", trimmed);
  else emit("create", trimmed);
}

onMounted(async () => {
  await nextTick();
  nameInput.value?.focus();
  nameInput.value?.select();
});
</script>

<template>
  <div class="fixed inset-0 z-40 flex items-center justify-center bg-black/45 px-4" @click.self="emit('close')">
    <div class="w-full max-w-sm rounded-xl border border-border bg-card p-4 shadow-2xl" @click.stop>
      <h2 class="text-sm font-bold text-foreground">
        {{ mode === "rename" ? t("libraryFolderDialog.renameFolder") : t("libraryFolderDialog.moveBooksToFolder", bookCount) }}
      </h2>

      <div v-if="mode === 'move' && folders.length" class="mt-3 max-h-64 space-y-0.5 overflow-y-auto">
        <button
          v-for="folder in folders"
          :key="folder.id"
          type="button"
          class="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm transition-colors hover:bg-muted disabled:cursor-default disabled:opacity-50"
          :disabled="folder.id === currentFolderId"
          @click="emit('pick', folder.id)"
        >
          <Folder :size="15" class="shrink-0 text-muted-foreground" />
          <span class="min-w-0 flex-1 truncate text-soft-foreground">{{ folder.name }}</span>
          <span class="text-[11px] tabular-nums text-muted-foreground">{{ folder.book_ids.length }}</span>
        </button>
      </div>

      <form class="mt-3 flex gap-2" @submit.prevent="submitName">
        <label class="relative min-w-0 flex-1">
          <FolderPlus
            v-if="mode === 'move'"
            :size="15"
            class="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground"
          />
          <input
            ref="nameInput"
            v-model="name"
            :placeholder="mode === 'move' ? t('libraryFolderDialog.newFolderName') : t('libraryFolderDialog.folderName')"
            class="h-9 w-full rounded-md border border-border/80 bg-card pr-3 text-sm outline-none focus:border-primary"
            :class="mode === 'move' ? 'pl-8' : 'pl-3'"
          >
        </label>
        <button
          type="submit"
          class="h-9 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground disabled:opacity-50"
          :disabled="!name.trim()"
        >
          {{ mode === "rename" ? t("libraryFolderDialog.change") : t("libraryFolderDialog.create") }}
        </button>
      </form>
    </div>
  </div>
</template>
