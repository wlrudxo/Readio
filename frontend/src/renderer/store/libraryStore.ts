import { t, type UiMessage } from "../i18n";
import { defineStore } from "pinia";
import { nextTick, ref, shallowReactive, shallowRef } from "vue";

import { apiUrl, fetchJson } from "../lib/api";

export type LibraryBookItem = {
  id: string;
  source_kind: "project" | "package";
  can_produce: boolean;
  package_version?: number;
  cover_version?: string;
  imported_at?: string | null;
  progress_error?: string;
  studio_progress?: {
    segment_count: number;
    /** Generated on any PC (shared timeline). */
    generated_count: number;
    generated_ranges: { start: number; end: number }[];
    /** WAV present on this PC, so it plays here. */
    local_count: number;
    local_ranges: { start: number; end: number }[];
    position_status: "none" | "resolved" | "unresolved";
    position_percent: number | null;
    position_segment_no: number | null;
    position_message: string | null;
    position_ui?: UiMessage;
  };
  listening?: {
    percent: number | null;
    remaining_ms: number | null;
    total_ms: number;
    position_resolved: boolean;
    has_position: boolean;
  };
  title: string;
  favorite?: boolean;
  metadata?: {
    title?: string | null;
    original_title?: string | null;
    author?: string | null;
    language?: string | null;
    published?: string | null;
    publisher?: string | null;
    isbn?: string | null;
    series?: string | null;
    label?: string | null;
    volume?: string | null;
    description?: string | null;
    extent?: string | number | null;
    character_count?: number | null;
    external_ids?: Record<string, string> | null;
    metadata_lookup?: {
      selected?: {
        title?: string | null;
      } | null;
    } | null;
    cover_image?: string | null;
  };
  library?: {
    author?: string | null;
    chapter_count?: number | null;
    character_count?: number | null;
    extract_progress_percent?: number | null;
    voice_generated_count?: number | null;
    voice_total_count?: number | null;
    voice_generation_percent?: number | null;
  };
  status?: Record<string, boolean>;
  paths?: Record<string, string | null | undefined>;
};

export function coverUrl(book: LibraryBookItem) {
  const revision = book.source_kind === "package" ? `version=${book.package_version}` : `v=${book.cover_version}`;
  return apiUrl(`/books/${encodeURIComponent(book.id)}/cover-thumbnail?${revision}`);
}

/** A book (library entry id) belongs to at most one folder; see library_folder_service.py. */
export type LibraryFolder = {
  id: string;
  name: string;
  /** The folder's manual order. */
  book_ids: string[];
};

/** Folders appear in the top-level manual order as `folder:<id>`. */
export const FOLDER_ENTRY_PREFIX = "folder:";

/** Studio (`project`) and Audiobooks (`package`) keep separate folders and orders. */
export type LibraryLayoutSection = LibraryBookItem["source_kind"];
export type LibraryLayout = {
  /** Top-level manual order of book ids and `folder:<id>` entries. */
  order: string[];
  folders: LibraryFolder[];
};

export const useLibraryStore = defineStore("library", () => {
  const books = shallowRef<LibraryBookItem[]>([]);
  const viewMode = ref<"grid" | "list">("grid");
  const scrollAnchors = new Map<string, { key: string; fraction: number }>();
  const layouts = ref<Record<LibraryLayoutSection, LibraryLayout>>({
    project: { order: [], folders: [] },
    package: { order: [], folders: [] },
  });
  const loading = ref(false);
  const progressPending = ref(0);
  const errorMessage = ref("");
  let hasLoaded = false;
  let request: AbortController | undefined;

  function cancelLoad() {
    request?.abort();
  }

  async function loadBooks(section: LibraryLayoutSection, visibleIds: () => string[] = () => []) {
    cancelLoad();
    request = new AbortController();
    const { signal } = request;
    loading.value = true;
    progressPending.value = 0;
    errorMessage.value = "";

    const pending = new Map<string, LibraryBookItem>();
    const post = (ids: string[]) => ({
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(ids), signal,
    });
    let readingProgress = false;
    async function readProgress() {
      readingProgress = true;
      await nextTick();
      while (!signal.aborted && pending.size) {
        const visible = visibleIds().filter(id => pending.has(id));
        const batch = visible.length ? visible.slice(0, 8) : [];
        if (!batch.length) {
          for (const id of pending.keys()) {
            batch.push(id);
            if (batch.length === 32) break;
          }
        }
        try {
          const result = await fetchJson<Record<string, Pick<LibraryBookItem, "studio_progress" | "status" | "library" | "progress_error">>>(
            "/books/studio-progress", post(batch), t("library.productionProgressUnavailable"),
          );
          if (signal.aborted) return;
          for (const id of batch) {
            const book = pending.get(id)!;
            const update = result[id];
            if (update.progress_error) {
              book.progress_error = update.progress_error;
              errorMessage.value ||= update.progress_error;
              continue;
            }
            book.studio_progress = update.studio_progress;
            book.status = update.status;
            book.library = { ...book.library, ...update.library };
          }
        } catch (error) {
          if (signal.aborted) return;
          const message = error instanceof Error ? error.message : String(error);
          errorMessage.value = message;
          for (const id of batch) pending.get(id)!.progress_error = message;
        }
        for (const id of batch) pending.delete(id);
        progressPending.value = pending.size;
      }
      readingProgress = false;
    }

    function append(items: LibraryBookItem[]) {
      const added = items.map(book => shallowReactive(book));
      books.value = [...books.value, ...added];
      if (section !== "project") return;
      for (const book of added) pending.set(book.id, book);
      progressPending.value = pending.size;
      if (!readingProgress) void readProgress();
    }

    try {
      // Only a failed connection while the backend starts warrants another attempt.
      for (let attempt = 1; !signal.aborted; attempt++) {
        try {
          const [catalog, folders] = await Promise.all([
            fetchJson<{ items: LibraryBookItem[]; remaining: string[] }>(
              `/books?section=${section}`, { signal }, t("library.libraryLookupFailed"),
            ),
            fetchJson<{ sections: Record<LibraryLayoutSection, LibraryLayout> }>(
              "/library/folders", { signal }, t("library.folderLookupFailed"),
            ),
          ]);
          if (signal.aborted) return;
          hasLoaded = true;
          layouts.value = folders.sections;
          books.value = [];
          append(catalog.items);
          for (let i = 0; i < catalog.remaining.length; i += 256) {
            const page = await fetchJson<{ items: LibraryBookItem[] }>(
              `/books/catalog/${section}`, post(catalog.remaining.slice(i, i + 256)), t("library.libraryLookupFailed"),
            );
            if (signal.aborted) return;
            append(page.items);
          }
          return;
        } catch (error) {
          if (signal.aborted) return;
          if (hasLoaded || !(error instanceof TypeError) || attempt >= 30) {
            errorMessage.value = error instanceof Error ? error.message : String(error);
            return;
          }
          await new Promise(resolve => setTimeout(resolve, 500));
        }
      }
    } finally {
      if (!signal.aborted) loading.value = false;
    }
  }

  async function updateLayout(
    section: LibraryLayoutSection,
    path: string,
    method: "POST" | "PUT" | "PATCH" | "DELETE",
    body?: unknown,
  ) {
    const layout = await fetchJson<LibraryLayout>(
      `/library/${section}/folders${path}`,
      {
        method,
        ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
      },
      t("library.couldNotUpdateFolder"),
    );
    layouts.value = { ...layouts.value, [section]: layout };
  }

  const folderPath = (folderId: string) => `/${encodeURIComponent(folderId)}`;
  /** `replaceEntry` puts the new folder where that entry was in the manual order. */
  const createFolder = (section: LibraryLayoutSection, name: string, bookIds: string[], replaceEntry?: string) =>
    updateLayout(section, "", "POST", { name, book_ids: bookIds, replace_entry: replaceEntry ?? null });
  const renameFolder = (section: LibraryLayoutSection, folderId: string, name: string) =>
    updateLayout(section, folderPath(folderId), "PATCH", { name });
  const deleteFolder = (section: LibraryLayoutSection, folderId: string) =>
    updateLayout(section, folderPath(folderId), "DELETE");
  /** Move books into a folder, or out of their folder when folderId is null. */
  const moveBooks = (section: LibraryLayoutSection, bookIds: string[], folderId: string | null) =>
    updateLayout(section, "/move", "POST", { book_ids: bookIds, folder_id: folderId });
  const setOrder = (section: LibraryLayoutSection, nextOrder: string[]) =>
    updateLayout(section, "/order", "PUT", { order: nextOrder });
  const setFolderBooks = (section: LibraryLayoutSection, folderId: string, bookIds: string[]) =>
    updateLayout(section, `${folderPath(folderId)}/books`, "PUT", { book_ids: bookIds });

  return {
    books,
    viewMode,
    scrollAnchors,
    layouts,
    createFolder,
    setOrder,
    setFolderBooks,
    renameFolder,
    deleteFolder,
    moveBooks,
    errorMessage,
    loading,
    progressPending,
    cancelLoad,
    loadBooks,
  };
});
