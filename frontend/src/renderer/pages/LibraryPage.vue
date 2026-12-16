<script setup lang="ts">
import { t, type UiMessage, translateMessage } from "../i18n";
import ListeningSyncButton from "../components/layout/ListeningSyncButton.vue";
import LibraryMetadataDialog, { type SegmentationStatusPayload } from "../components/library/LibraryMetadataDialog.vue";
import LibraryBookCard from "../components/library/LibraryBookCard.vue";
import LibraryFolderDialog from "../components/library/LibraryFolderDialog.vue";
import LibraryFolderTile from "../components/library/LibraryFolderTile.vue";
import LibraryProgressBar from "../components/library/LibraryProgressBar.vue";
import LibraryTextCover from "../components/library/LibraryTextCover.vue";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { storeToRefs } from "pinia";
import { useRoute, useRouter } from "vue-router";
import {
  BookPlus,
  ChevronDown,
  ChevronLeft,
  Folder,
  FileText,
  Filter,
  Grid3X3,
  Headphones,
  List,
  Search,
  Star,
} from "lucide-vue-next";
import { fetchJson } from "../lib/api";
import { LIBRARY_SECTIONS, librarySectionForTab } from "../lib/librarySections";
import { invokeElectron } from "../lib/electronBridge";
import { runTtsStreamJob } from "../lib/ttsStreamJob";
import { invalidateViewerDocumentCache } from "../composables/useViewerDocument";
import { useHoverTooltip } from "../composables/useHoverTooltip";
import { useAppSettingsStore } from "../store/appSettingsStore";
import { useConfirmStore } from "../store/confirmStore";
import { coverUrl, FOLDER_ENTRY_PREFIX, useLibraryStore, type LibraryBookItem, type LibraryFolder } from "../store/libraryStore";
import { useToastStore } from "../store/toastStore";
import { useUiStore } from "../store/uiStore";

type BookItem = LibraryBookItem;

type ProjectLocationPayload = {
  book_id: string;
  project_dir: string;
  source_dir: string;
  source_epub: string;
};

type DocumentV2StatusPayload = {
  segmentation?: SegmentationStatusPayload;
};

type RebuildPreviewPayload = {
  current?: {
    count?: number;
  };
  next?: {
    count?: number;
  };
  diff?: {
    count_delta?: number;
    kept_uid_count?: number;
    added_uid_count?: number;
    removed_uid_count?: number;
    renumbered_uid_count?: number;
  };
};

type ShellOpenPathResult = {
  ok: boolean;
  error: string | null;
};

type LibraryFilter = "all" | "favorite" | "active" | "complete" | "text-ready" | "needs-voice";
type LibrarySortMode = "custom" | "recent" | "title" | "author" | "voice";

const LIBRARY_FILTER_STORAGE_KEY = "ai-audiobookmaker.library.filter";
const LIBRARY_FILTER_VALUES = new Set<LibraryFilter>(["all", "favorite", "active", "complete", "text-ready", "needs-voice"]);
const LIBRARY_SORT_STORAGE_KEY = "ai-audiobookmaker.library.sort";
const LIBRARY_SORT_VALUES = new Set<LibrarySortMode>(["custom", "recent", "title", "author", "voice"]);

const libraryStore = useLibraryStore();
const { books, layouts, loading, progressPending, errorMessage, viewMode } = storeToRefs(libraryStore);
const { isSidebarCollapsed } = storeToRefs(useUiStore());
const route = useRoute();
const router = useRouter();
const librarySection = computed(() => librarySectionForTab(route.query.tab));
const isStudio = computed(() => librarySection.value.sourceKind === "project");
const sectionBooks = computed(() => books.value.filter((book) => book.source_kind === librarySection.value.sourceKind));
// Each library tab has its own folders and manual order.
const layoutSection = computed(() => librarySection.value.sourceKind);
const folders = computed(() => layouts.value[layoutSection.value].folders);
const order = computed(() => layouts.value[layoutSection.value].order);
const searchQuery = ref("");
const selectedFilter = ref<LibraryFilter>(readStoredLibraryFilter());
const sortMode = ref<LibrarySortMode>(readStoredLibrarySort());
const filterMenuOpen = ref(false);
const sortMenuOpen = ref(false);
const addMenuOpen = ref(false);
type PublishResult = { counts: { published: number; skipped: number; failed: number }; books: { book_id: string; status: string; error?: string; ui?: UiMessage }[] };
const publishingReadio = ref(false);
const readioPublishResult = ref<PublishResult | null>(null);

async function publishReadioLibrary() {
  addMenuOpen.value = false;
  if (publishingReadio.value) return;
  publishingReadio.value = true;
  readioPublishResult.value = null;
  const ids = [...selectedIds.value];
  try {
    const job = await runTtsStreamJob<PublishResult>({
      endpoint: "/readio-library/publish/stream",
      request: { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ book_ids: ids.length ? ids : null }) },
      title: t("library.publishReadioLibrary"), initialDetail: t("library.checkingChangedBooks"), total: ids.length || totalBooks.value,
      progressDetail: event => event.message ?? t("library.publishingLibrary"), errorMessage: t("library.readioLibraryPublishFailed"),
    });
    if (!job.result) throw new Error(t("library.noPublishingResult"));
    readioPublishResult.value = job.result;
    const counts = job.result.counts;
    const summary = t("library.publishCounts", counts.published, counts.skipped, counts.failed);
    if (counts.failed) job.fail(summary);
    else job.finish(summary);
    toastStore.pushToast({ type: counts.failed ? "error" : "success", message: t("library.readioResult", summary) });
  } catch (error) {
    toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : String(error) });
  } finally {
    publishingReadio.value = false;
  }
}
const contextMenu = ref<{
  open: boolean;
  x: number;
  y: number;
  book: BookItem | null;
}>({
  open: false,
  x: 0,
  y: 0,
  book: null,
});
const metadataDialogBook = ref<BookItem | null>(null);
const metadataSegmentation = ref<SegmentationStatusPayload | null>(null);
const metadataSegmentationLoading = ref(false);
let metadataRequestId = 0;
const deleting = ref(false);
const busyBookAction = ref<{ bookId: string; action: "open-folder" | "rebuild" | "reset" } | null>(null);
const appSettingsStore = useAppSettingsStore();
const confirmStore = useConfirmStore();
const toastStore = useToastStore();
const hideVisualAssets = computed(() => appSettingsStore.appSettings.hideVisualAssets);
const progressAlwaysVisible = computed(() => appSettingsStore.appSettings.libraryProgressAlwaysVisible);
const { showTooltip, hideTooltip } = useHoverTooltip();

const totalBooks = computed(() => sectionBooks.value.length);
const activeBooks = computed(() => sectionBooks.value.filter((book) => libraryProgressPercent(book) > 0 && libraryProgressPercent(book) < 100));
const completeBooks = computed(() => sectionBooks.value.filter((book) => libraryProgressPercent(book) >= 100));
const textReadyBooks = computed(() => sectionBooks.value.filter((book) => Boolean(book.status?.segments_v2_ready || book.status?.document_model_v2_ready)));

const filterItems = computed(() => [
  { value: "all" as const, get label() { return t("tocSidebar.all"); }, count: () => totalBooks.value },
  { value: "favorite" as const, get label() { return t("libraryBookCard.favorites"); }, count: () => sectionBooks.value.filter((book) => Boolean(book.favorite)).length },
  { value: "active" as const, label: isStudio.value ? t("library.inProgress") : t("library.listening"), count: () => activeBooks.value.length },
  { value: "complete" as const, label: isStudio.value ? t("library.produced") : t("library.finished"), count: () => completeBooks.value.length },
  ...(isStudio.value ? [
    { value: "text-ready" as const, get label() { return t("library.textReady"); }, count: () => textReadyBooks.value.length },
    { value: "needs-voice" as const, get label() { return t("library.awaitingAudio"); }, count: () => sectionBooks.value.filter((book) => libraryProgressPercent(book) === 0).length },
  ] : []),
]);

const selectedFilterItem = computed(() =>
  filterItems.value.find((item) => item.value === selectedFilter.value) ?? { value: "all" as const, get label() { return t("tocSidebar.all"); }, count: totalBooks.value },
);
const sortItems = [
  { value: "custom" as const, get label() { return t("library.custom"); } },
  { value: "recent" as const, get label() { return t("library.recent"); } },
  { value: "title" as const, get label() { return t("library.byTitle"); } },
  { value: "author" as const, get label() { return t("library.byAuthor"); } },
  { value: "voice" as const, get label() { return t("library.byProgress"); } },
];
const selectedSortItem = computed(() =>
  sortItems.find((item) => item.value === sortMode.value) ?? sortItems[0],
);

const filteredBooks = computed(() => {
  const query = searchQuery.value.trim().toLocaleLowerCase();
  const filtered = sectionBooks.value.filter((book) => {
    if (selectedFilter.value === "active" && !(libraryProgressPercent(book) > 0 && libraryProgressPercent(book) < 100)) return false;
    if (selectedFilter.value === "favorite" && !book.favorite) return false;
    if (selectedFilter.value === "complete" && libraryProgressPercent(book) < 100) return false;
    if (selectedFilter.value === "text-ready" && !book.status?.segments_v2_ready && !book.status?.document_model_v2_ready) return false;
    if (selectedFilter.value === "needs-voice" && libraryProgressPercent(book) !== 0) return false;
    if (!query) return true;
    const haystack = [
      displayBookTitle(book),
      formatAuthor(book),
      book.metadata?.publisher,
      book.metadata?.isbn,
      book.metadata?.series,
      book.metadata?.label,
    ].join(" ").toLocaleLowerCase();
    return haystack.includes(query);
  });
  return [...filtered].sort((left, right) => {
    if (sortMode.value === "title") return displayBookTitle(left).localeCompare(displayBookTitle(right));
    if (sortMode.value === "author") return formatAuthor(left).localeCompare(formatAuthor(right));
    if (sortMode.value === "voice") return libraryProgressPercent(right) - libraryProgressPercent(left);
    // UTC import times sort lexically. Undated projects follow the dated books in their old ID order.
    return (right.imported_at ?? "").localeCompare(left.imported_at ?? "") || right.id.localeCompare(left.id);
  });
});

// Folders: the open folder is the `folder` route query, so the back button leaves it.
const currentFolderId = computed(() => (typeof route.query.folder === "string" ? route.query.folder : null));
const currentFolder = computed(() => folders.value.find((folder) => folder.id === currentFolderId.value) ?? null);
const folderByBook = computed(() => new Map(folders.value.flatMap((folder) => folder.book_ids.map((id) => [id, folder.id] as const))));
// Searching or filtering looks through every folder; the plain shelf groups books into folder tiles.
const showFolderTiles = computed(() => !currentFolderId.value && selectedFilter.value === "all" && !searchQuery.value.trim());
const visibleBooks = computed(() => {
  if (currentFolderId.value) return filteredBooks.value.filter((book) => folderByBook.value.get(book.id) === currentFolderId.value);
  if (showFolderTiles.value) return filteredBooks.value.filter((book) => !folderByBook.value.has(book.id));
  return filteredBooks.value;
});
const filteredById = computed(() => new Map(filteredBooks.value.map((book) => [book.id, book])));
const folderTiles = computed(() => showFolderTiles.value
  ? folders.value.map((folder) => ({ folder, books: folder.book_ids.flatMap((id) => filteredById.value.get(id) ?? []) }))
  : []);

type ShelfEntry =
  | { key: string; kind: "folder"; folder: LibraryFolder; books: BookItem[] }
  | { key: string; kind: "book"; book: BookItem };
type DropZone = "before" | "after" | "into" | "merge";

// Manual order ("사용자 지정") is kept on the server, so other sorts never overwrite it.
const canReorder = computed(() => sortMode.value === "custom" && selectedFilter.value === "all" && !searchQuery.value.trim());
const shelfEntries = computed<ShelfEntry[]>(() => {
  const entries: ShelfEntry[] = [
    ...folderTiles.value.map((tile) => ({ key: FOLDER_ENTRY_PREFIX + tile.folder.id, kind: "folder" as const, ...tile })),
    ...visibleBooks.value.map((book) => ({ key: book.id, kind: "book" as const, book })),
  ];
  if (sortMode.value !== "custom") return entries;
  const savedOrder = currentFolderId.value ? currentFolder.value?.book_ids ?? [] : order.value;
  const rank = new Map(savedOrder.map((key, index) => [key, index]));
  // Entries not in the saved order yet (new imports, new folders) lead, in their recent order.
  return entries.sort((left, right) => (rank.get(left.key) ?? -1) - (rank.get(right.key) ?? -1));
});
// Shelf: all books and folders; folder: its books; search/filter: matches out of all books.
const shelfCountLabel = computed(() => {
  if (currentFolderId.value) return t("libraryFolderTile.books", visibleBooks.value.length);
  if (showFolderTiles.value) return folders.value.length ? t("library.booksFolders", totalBooks.value, folders.value.length) : t("libraryFolderTile.books", totalBooks.value);
  return `${filteredBooks.value.length}/${totalBooks.value}`;
});
const shelfCountTitle = computed(() => (currentFolderId.value || showFolderTiles.value ? undefined : t("library.matchingBooksAllBooks")));
const shelfBookIds = computed(() => shelfEntries.value.flatMap((entry) => (entry.kind === "book" ? [entry.book.id] : [])));

const selectedIds = ref<Set<string>>(new Set());
let selectionAnchorId: string | null = null;
/** `entryKey` is the dragged card; `bookIds` are the books it carries (the selection when dragging a selected book). */
const dragging = ref<{ entryKey: string; bookIds: string[] } | null>(null);
const dropTarget = ref<{ key: string; zone: DropZone } | null>(null);
const folderDialog = ref<{ mode: "move" | "rename"; bookIds: string[]; folder?: LibraryFolder } | null>(null);
const folderMenu = ref<{ x: number; y: number; folder: LibraryFolder } | null>(null);

// Keep the full order for selection and drops. Mount only the rows around the shell viewport.
const shelf = ref<HTMLElement | null>(null);
const shelfWidth = ref(0);
const viewportHeight = ref(0);
const viewportTop = ref(0);
let scroller: HTMLElement | null = null;
let resizeObserver: ResizeObserver | undefined;
const gap = 20;
const columns = computed(() => viewMode.value === "list" ? 1 : Math.max(1, Math.floor((shelfWidth.value + gap) / (170 + gap))));
const cardWidth = computed(() => (shelfWidth.value + gap) / columns.value - gap);
const rowHeight = computed(() => viewMode.value === "list" ? 73 : cardWidth.value * 10 / 7 + gap);
const shelfHeight = computed(() => Math.ceil(shelfEntries.value.length / columns.value) * rowHeight.value
  - (viewMode.value === "grid" ? gap : 0));
const firstRow = computed(() => Math.max(0, Math.floor(viewportTop.value / rowHeight.value)));
const renderedEntries = computed(() => {
  const entries = shelfEntries.value;
  const start = Math.max(0, firstRow.value - 1) * columns.value;
  const end = (firstRow.value + Math.ceil(viewportHeight.value / rowHeight.value) + 2) * columns.value;
  const result = entries.slice(start, end).map((entry, i) => ({ entry, index: start + i }));
  // Removing the native drag source while auto-scrolling cancels the drag in Chromium.
  if (dragging.value) {
    const index = entries.findIndex(entry => entry.key === dragging.value!.entryKey);
    if (index >= 0 && (index < start || index >= end)) result.push({ entry: entries[index], index });
  }
  return result;
});

function cardStyle(index: number) {
  return {
    top: `${Math.floor(index / columns.value) * rowHeight.value}px`,
    left: `${(index % columns.value) * (cardWidth.value + gap)}px`,
    width: `${cardWidth.value}px`,
  };
}

function measureShelf() {
  const rect = shelf.value!.getBoundingClientRect();
  shelfWidth.value = rect.width;
  viewportHeight.value = scroller?.clientHeight ?? window.innerHeight;
  viewportTop.value = (scroller?.getBoundingClientRect().top ?? 0) - rect.top;
}

const shelfKey = computed(() => JSON.stringify([layoutSection.value, currentFolderId.value, selectedFilter.value, sortMode.value]));
function handleShelfScroll() {
  measureShelf();
  if (!scroller || searchQuery.value || (loading.value && !scroller.scrollTop)) return;
  const row = scroller.scrollTop / rowHeight.value;
  const entry = shelfEntries.value[Math.floor(row) * columns.value];
  if (entry && row > 0) libraryStore.scrollAnchors.set(shelfKey.value, { key: entry.key, fraction: row % 1 });
  else libraryStore.scrollAnchors.delete(shelfKey.value);
}

function restoreShelf() {
  if (!scroller) return;
  // A short search result hides the scrollbar and changes the grid's column width.
  measureShelf();
  const anchor = !searchQuery.value && libraryStore.scrollAnchors.get(shelfKey.value);
  const index = anchor ? shelfEntries.value.findIndex(entry => entry.key === anchor.key) : -1;
  scroller.scrollTop = anchor && index >= 0 ? (Math.floor(index / columns.value) + anchor.fraction) * rowHeight.value : 0;
  measureShelf();
}

watch([shelfKey, searchQuery, viewMode], restoreShelf, { flush: "post" });
watch(() => loading.value || (progressPending.value > 0 &&
  (sortMode.value === "voice" || !["all", "favorite"].includes(selectedFilter.value))), busy => {
  if (!busy) restoreShelf();
}, { flush: "post" });

function openFolder(folderId: string) {
  void router.push({ path: "/library", query: { ...route.query, folder: folderId } });
}

function closeFolder() {
  const { folder: _folder, ...query } = route.query;
  void router.push({ path: "/library", query });
}

function clearSelection() {
  selectedIds.value = new Set();
  selectionAnchorId = null;
}

/** Ctrl/Cmd toggles, Shift extends from the last toggled book, a plain click opens the book. */
function handleBookClick(event: MouseEvent, book: BookItem) {
  if (event.ctrlKey || event.metaKey) {
    const next = new Set(selectedIds.value);
    if (next.has(book.id)) next.delete(book.id);
    else next.add(book.id);
    selectedIds.value = next;
    selectionAnchorId = book.id;
    return;
  }
  if (event.shiftKey && selectionAnchorId) {
    const ids = shelfBookIds.value;
    const [from, to] = [ids.indexOf(selectionAnchorId), ids.indexOf(book.id)].sort((a, b) => a - b);
    if (from >= 0) {
      selectedIds.value = new Set([...selectedIds.value, ...ids.slice(from, to + 1)]);
      return;
    }
  }
  clearSelection();
  void router.push(`/viewer/${book.id}`);
}

/** Actions on a selected book apply to the whole selection. */
function actionBookIds(book: BookItem) {
  return selectedIds.value.has(book.id) ? [...selectedIds.value] : [book.id];
}

async function runFolderChange(change: () => Promise<void>) {
  try {
    await change();
    clearSelection();
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("library.couldNotUpdateFolder"),
      durationMs: 3600,
    });
  }
}

function openMoveDialog(bookIds: string[]) {
  closeContextMenu();
  folderDialog.value = { mode: "move", bookIds };
}

// Inline rename of the open folder: double-click the name, Enter or blur saves, Esc cancels.
const folderNameDraft = ref<string | null>(null);
const folderNameInput = ref<HTMLInputElement | null>(null);

async function startFolderRename() {
  if (!currentFolder.value) return;
  folderNameDraft.value = currentFolder.value.name;
  await nextTick();
  folderNameInput.value?.select();
}

async function commitFolderName() {
  const name = folderNameDraft.value?.trim();
  const folder = currentFolder.value;
  folderNameDraft.value = null;
  if (!folder || !name || name === folder.name) return;
  await runFolderChange(() => libraryStore.renameFolder(layoutSection.value, folder.id, name));
}

function openRenameDialog(folder: LibraryFolder) {
  folderMenu.value = null;
  folderDialog.value = { mode: "rename", bookIds: [], folder };
}

async function handleFolderPick(folderId: string) {
  const bookIds = folderDialog.value!.bookIds;
  folderDialog.value = null;
  await runFolderChange(() => libraryStore.moveBooks(layoutSection.value, bookIds, folderId));
}

async function handleFolderCreate(name: string) {
  const bookIds = folderDialog.value!.bookIds;
  folderDialog.value = null;
  await runFolderChange(() => libraryStore.createFolder(layoutSection.value, name, bookIds));
}

async function handleFolderRename(name: string) {
  const folderId = folderDialog.value!.folder!.id;
  folderDialog.value = null;
  await runFolderChange(() => libraryStore.renameFolder(layoutSection.value, folderId, name));
}

async function removeFromFolder(bookIds: string[]) {
  closeContextMenu();
  await runFolderChange(() => libraryStore.moveBooks(layoutSection.value, bookIds, null));
}

async function confirmDeleteFolder(folder: LibraryFolder) {
  folderMenu.value = null;
  const confirmed = await confirmStore.openConfirm({
    title: t("library.deleteFolder"),
    message: folder.name,
    details: [t("library.booksWillReturnToTheLibrary")],
    confirmText: t("library.deleteFolderAction"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "danger",
  });
  if (!confirmed) return;
  await runFolderChange(() => libraryStore.deleteFolder(layoutSection.value, folder.id));
  if (currentFolderId.value === folder.id) closeFolder();
}

function openFolderMenu(event: MouseEvent, folder: LibraryFolder) {
  closeContextMenu();
  folderMenu.value = { x: event.clientX, y: event.clientY, folder };
  void fitMenuInWindow(folderMenuEl, folderMenu.value);
}

function startEntryDrag(event: DragEvent, entry: ShelfEntry) {
  dragging.value = { entryKey: entry.key, bookIds: entry.kind === "book" ? actionBookIds(entry.book) : [] };
  autoScrollTarget = scrollingAncestor(event.currentTarget as HTMLElement);
  event.dataTransfer!.effectAllowed = "move";
  event.dataTransfer!.setData("text/plain", entry.key);
}

function endDrag() {
  dragging.value = null;
  dropTarget.value = null;
  autoScrollSpeed = 0;
  autoScrollTarget = null;
}

// Windows swallows the mouse wheel during a native drag, so the shelf scrolls when a dragged
// card nears the top or bottom edge of the scrolling area (or leaves it), faster the closer it gets.
const AUTO_SCROLL_EDGE_PX = 90;
const AUTO_SCROLL_MAX_PX_PER_FRAME = 24;
let autoScrollSpeed = 0;
let autoScrollFrame = 0;
let autoScrollTarget: HTMLElement | null = null;

/** The app shell, not this page, owns the scrollbar; find whichever ancestor actually scrolls. */
function scrollingAncestor(element: HTMLElement) {
  for (let node = element.parentElement; node; node = node.parentElement) {
    if (["auto", "scroll"].includes(getComputedStyle(node).overflowY)) return node;
  }
  return null;
}

function handleWindowDragOver(event: DragEvent) {
  if (!dragging.value || !autoScrollTarget) return;
  const rect = autoScrollTarget.getBoundingClientRect();
  const fromTop = event.clientY - rect.top;
  const fromBottom = rect.bottom - event.clientY;
  const depth = fromTop < AUTO_SCROLL_EDGE_PX ? fromTop - AUTO_SCROLL_EDGE_PX
    : fromBottom < AUTO_SCROLL_EDGE_PX ? AUTO_SCROLL_EDGE_PX - fromBottom : 0;
  autoScrollSpeed = Math.max(-AUTO_SCROLL_MAX_PX_PER_FRAME, Math.min(AUTO_SCROLL_MAX_PX_PER_FRAME, Math.round(depth / 4)));
  if (autoScrollSpeed && !autoScrollFrame) autoScrollFrame = window.requestAnimationFrame(stepAutoScroll);
}

function stepAutoScroll() {
  autoScrollFrame = 0;
  if (!dragging.value || !autoScrollSpeed || !autoScrollTarget) return;
  autoScrollTarget.scrollTop += autoScrollSpeed;
  autoScrollFrame = window.requestAnimationFrame(stepAutoScroll);
}

/** Edges reorder (manual order only); the middle of a book merges into a new folder, a folder takes books. */
function dropZoneFor(event: DragEvent, entry: ShelfEntry, axis: "x" | "y"): DropZone | null {
  const drag = dragging.value;
  if (!drag || drag.entryKey === entry.key || (entry.kind === "book" && drag.bookIds.includes(entry.book.id))) return null;
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
  const ratio = axis === "x" ? (event.clientX - rect.left) / rect.width : (event.clientY - rect.top) / rect.height;
  const half: DropZone = ratio < 0.5 ? "before" : "after";
  if (canReorder.value && (ratio < 0.25 || ratio > 0.75)) return half;
  if (drag.bookIds.length === 0) return canReorder.value ? half : null;
  if (entry.kind === "folder") return "into";
  if (showFolderTiles.value) return "merge";
  return canReorder.value ? half : null;
}

function handleEntryDragOver(event: DragEvent, entry: ShelfEntry, axis: "x" | "y") {
  const zone = dropZoneFor(event, entry, axis);
  if (!zone) {
    dropTarget.value = null;
    return;
  }
  event.preventDefault();
  dropTarget.value = { key: entry.key, zone };
}

function handleEntryDragLeave(event: DragEvent, entry: ShelfEntry) {
  const inside = (event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null);
  if (!inside && dropTarget.value?.key === entry.key) dropTarget.value = null;
}

function dropZoneOf(entry: ShelfEntry) {
  return dropTarget.value?.key === entry.key ? dropTarget.value.zone : null;
}

/** Common leading part of the titles ("魔女の旅々１２", "魔女の旅々１３" -> "魔女の旅々"). */
function suggestFolderName(bookIds: string[]) {
  const titles = bookIds.map((id) => displayBookTitle(books.value.find((book) => book.id === id)).normalize("NFKC"));
  let prefix = titles[0];
  for (const title of titles.slice(1)) {
    while (!title.startsWith(prefix)) prefix = prefix.slice(0, -1);
  }
  prefix = prefix.replace(/[\s\d・:：\-~〜(（【<＜〈「『]+$/u, "").trim();
  return prefix.length >= 2 ? prefix : t("library.newFolder");
}

async function handleEntryDrop(entry: ShelfEntry) {
  const drag = dragging.value;
  const zone = dropZoneOf(entry);
  endDrag();
  if (!drag || !zone) return;
  if (zone === "into" && entry.kind === "folder") {
    await runFolderChange(() => libraryStore.moveBooks(layoutSection.value, drag.bookIds, entry.folder.id));
    return;
  }
  const keys = shelfEntries.value.map((item) => item.key);
  // Keep saved entries that are not on screen (e.g. books whose files are unavailable) where they are.
  const keySet = new Set(keys);
  const keepOffscreen = (next: string[]) => [...next, ...order.value.filter((key) => !keySet.has(key))];
  if (zone === "merge" && entry.kind === "book") {
    const bookIds = [entry.book.id, ...drag.bookIds];
    await runFolderChange(async () => {
      if (!order.value.includes(entry.key)) await libraryStore.setOrder(layoutSection.value, keepOffscreen(keys));
      await libraryStore.createFolder(layoutSection.value, suggestFolderName(bookIds), bookIds, entry.key);
    });
    return;
  }
  const moving = new Set(drag.bookIds.length ? drag.bookIds : [drag.entryKey]);
  const rest = keys.filter((key) => !moving.has(key));
  const index = rest.indexOf(entry.key) + (zone === "after" ? 1 : 0);
  const next = [...rest.slice(0, index), ...keys.filter((key) => moving.has(key)), ...rest.slice(index)];
  const folderId = currentFolderId.value;
  await runFolderChange(() => (folderId ? libraryStore.setFolderBooks(layoutSection.value, folderId, next) : libraryStore.setOrder(layoutSection.value, keepOffscreen(next))));
}

async function dropOutOfFolder() {
  const drag = dragging.value;
  endDrag();
  if (drag?.bookIds.length) await runFolderChange(() => libraryStore.moveBooks(layoutSection.value, drag.bookIds, null));
}

async function loadBooks() {
  await libraryStore.loadBooks(layoutSection.value, () => {
    const top = Math.floor((scroller?.scrollTop ?? 0) / rowHeight.value) * columns.value;
    const visible = renderedEntries.value.filter(({ entry }) => entry.kind === "book");
    return visible.sort((a, b) => Number(a.index < top) - Number(b.index < top)).map(({ entry }) => entry.key);
  });
}

function readStoredLibraryFilter(): LibraryFilter {
  const stored = window.localStorage.getItem(LIBRARY_FILTER_STORAGE_KEY);
  return LIBRARY_FILTER_VALUES.has(stored as LibraryFilter) ? stored as LibraryFilter : "all";
}

function readStoredLibrarySort(): LibrarySortMode {
  const stored = window.localStorage.getItem(LIBRARY_SORT_STORAGE_KEY);
  return LIBRARY_SORT_VALUES.has(stored as LibrarySortMode) ? stored as LibrarySortMode : "custom";
}

function selectLibraryFilter(value: LibraryFilter) {
  selectedFilter.value = value;
  filterMenuOpen.value = false;
}

function selectLibrarySort(value: LibrarySortMode) {
  sortMode.value = value;
  sortMenuOpen.value = false;
}

async function addBook() {
  addMenuOpen.value = false;
  const epubPath = await invokeElectron<string | null>("dialog:pick-epub");
  if (!epubPath) {
    return;
  }

  loading.value = true;
  errorMessage.value = "";
  try {
    await fetchJson(
      "/books/import-epub",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          source_epub: epubPath,
        }),
      },
      t("app.importFailed"),
    );

    if (isStudio.value) await loadBooks();
    await router.push({ path: "/library", query: { tab: "studio" } });
    selectedFilter.value = "all";
    searchQuery.value = "";
  } catch (error) {
    console.error(error);
    errorMessage.value = t("library.epubImportFailed", error instanceof Error ? error.message : String(error));
  } finally {
    loading.value = false;
  }
}

async function importAudiobook() {
  addMenuOpen.value = false;
  errorMessage.value = "";
  try {
    const path = await invokeElectron<string | null>("dialog:pick-package");
    if (!path) return;
    loading.value = true;
    await fetchJson("/packages/import", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }),
    });
    if (!isStudio.value) await loadBooks();
    await router.push({ path: "/library", query: { tab: "audiobooks" } });
    selectedFilter.value = "all";
    searchQuery.value = "";
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : t("library.packageImportFailed");
  } finally {
    loading.value = false;
  }
}

async function deleteBook(book: BookItem | null) {
  if (!book) {
    return;
  }
  deleting.value = true;
  errorMessage.value = "";
  try {
    await fetchJson(
      `/books/${encodeURIComponent(book.id)}`,
      {
        method: "DELETE",
      },
      t("app.deleteFailed"),
    );
    await loadBooks();
  } catch (error) {
    console.error(error);
    const detail = error instanceof Error && error.message ? ` ${error.message}` : "";
    errorMessage.value = t("library.couldNotDeleteBook", detail);
  } finally {
    deleting.value = false;
  }
}

async function toggleFavorite(book: BookItem | null) {
  if (!book) return;
  closeContextMenu();
  const nextFavorite = !book.favorite;
  try {
    const updated = await fetchJson<BookItem>(
      `/books/${encodeURIComponent(book.id)}/favorite`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ favorite: nextFavorite }),
      },
      t("library.couldNotUpdateFavorite"),
    );
    book.favorite = Boolean(updated.favorite);
  } catch (error) {
    console.error(error);
    toastStore.pushToast({
      type: "error",
      message: t("library.couldNotUpdateFavorite"),
      durationMs: 3200,
    });
  }
}

async function confirmDeleteBook(book: BookItem) {
  closeContextMenu();
  const confirmed = await confirmStore.openConfirm({
    title: t("library.deleteBook"),
    message: displayBookTitle(book),
    details: [book.can_produce ? t("library.theProjectFolderAndExtractedFiles") : t("library.removeFromLibraryImportAgainTo")],
    confirmText: t("library.delete"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "danger",
  });
  if (!confirmed) {
    return;
  }
  await deleteBook(book);
}

function formatAuthor(book: BookItem) {
  return book.library?.author || book.metadata?.author || t("library.unknownAuthor");
}

function displayBookTitle(book: BookItem | null | undefined) {
  return book?.metadata?.title || book?.metadata?.metadata_lookup?.selected?.title || book?.title || "-";
}

function voiceProgressPercent(book: BookItem) {
  if (book.studio_progress) {
    return book.studio_progress.segment_count ? book.studio_progress.generated_count / book.studio_progress.segment_count * 100 : 0;
  }
  const percent = Number(book.library?.voice_generation_percent ?? 0);
  if (!Number.isFinite(percent)) return 0;
  return Math.min(100, Math.max(0, percent));
}

function libraryProgressPercent(book: BookItem) {
  // Unknown progress sorts last and never matches "음성 대기".
  if (book.source_kind === "package") return book.listening?.percent ?? -1;
  return book.studio_progress ? voiceProgressPercent(book) : -1;
}

function isBookActionBusy(book: BookItem | null, action?: "open-folder" | "rebuild" | "reset") {
  if (!book || busyBookAction.value?.bookId !== book.id) return false;
  return action ? busyBookAction.value.action === action : true;
}

function closeContextMenu() {
  contextMenu.value.open = false;
  contextMenu.value.book = null;
}

const contextMenuEl = ref<HTMLElement | null>(null);
const folderMenuEl = ref<HTMLElement | null>(null);
const MENU_EDGE_MARGIN_PX = 8;

/** Menus open right/below the cursor; where that would leave the window, they open left/above it. */
async function fitMenuInWindow(menu: { value: HTMLElement | null }, position: { x: number; y: number }) {
  await nextTick();
  const rect = menu.value!.getBoundingClientRect();
  if (position.x + rect.width > window.innerWidth - MENU_EDGE_MARGIN_PX) {
    position.x = Math.max(MENU_EDGE_MARGIN_PX, position.x - rect.width);
  }
  if (position.y + rect.height > window.innerHeight - MENU_EDGE_MARGIN_PX) {
    position.y = Math.max(MENU_EDGE_MARGIN_PX, position.y - rect.height);
  }
}

function openContextMenu(event: MouseEvent, book: BookItem) {
  event.preventDefault();
  folderMenu.value = null;
  contextMenu.value = {
    open: true,
    x: event.clientX,
    y: event.clientY,
    book,
  };
  void fitMenuInWindow(contextMenuEl, contextMenu.value);
}

async function showMetadata(book: BookItem) {
  const requestId = ++metadataRequestId;
  metadataDialogBook.value = book;
  metadataSegmentation.value = null;
  metadataSegmentationLoading.value = book.can_produce;
  closeContextMenu();
  if (!book.can_produce) return;
  try {
    const payload = await fetchJson<DocumentV2StatusPayload>(
      `/books/${encodeURIComponent(book.id)}/document-v2/status`,
      undefined,
      t("project.couldNotLoadSegmentationRuleStatus"),
    );
    if (requestId === metadataRequestId && metadataDialogBook.value?.id === book.id) {
      metadataSegmentation.value = payload.segmentation ?? null;
    }
  } catch (error) {
    console.error(error);
  } finally {
    if (requestId === metadataRequestId && metadataDialogBook.value?.id === book.id) {
      metadataSegmentationLoading.value = false;
    }
  }
}

async function openProjectFolder(book: BookItem | null) {
  if (!book || isBookActionBusy(book)) return;
  closeContextMenu();
  busyBookAction.value = { bookId: book.id, action: "open-folder" };
  try {
    const location = await fetchJson<ProjectLocationPayload>(
      `/books/${encodeURIComponent(book.id)}/project-location`,
      undefined,
      t("library.couldNotLocateProjectFolder"),
    );
    const result = await invokeElectron<ShellOpenPathResult>("shell:open-path", location.project_dir);
    if (!result?.ok) {
      throw new Error(result?.error || t("library.couldNotOpenProjectFolder"));
    }
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("library.couldNotOpenProjectFolder"),
      durationMs: 3600,
    });
  } finally {
    busyBookAction.value = null;
  }
}

function formatCountDelta(value: number) {
  if (value === 0) return "0";
  return value > 0 ? `+${value}` : String(value);
}

function buildRebuildPreviewDetails(payload: RebuildPreviewPayload | null) {
  if (!payload) {
    return [t("library.previewUnavailableRebuildWillUseCurrent")];
  }
  const diff = payload.diff ?? {};
  return [
    t("segments.currentSegments", Number(payload.current?.count ?? 0)),
    t("segments.afterRebuild", Number(payload.next?.count ?? 0), formatCountDelta(Number(diff.count_delta ?? 0))),
    t("library.keptUIDs", Number(diff.kept_uid_count ?? 0)),
    t("segments.uidsAddedRemoved", Number(diff.added_uid_count ?? 0), Number(diff.removed_uid_count ?? 0)),
    t("segments.renumberedUIDs", Number(diff.renumbered_uid_count ?? 0)),
  ];
}

async function regenerateSegments(book: BookItem | null) {
  if (!book || isBookActionBusy(book)) return;
  closeContextMenu();
  let preview: RebuildPreviewPayload | null = null;
  try {
    preview = await fetchJson<RebuildPreviewPayload>(
      `/books/${encodeURIComponent(book.id)}/document-v2/rebuild-preview`,
      undefined,
      t("library.couldNotLoadRebuildPreview"),
    );
  } catch (error) {
    console.error(error);
  }

  const confirmed = await confirmStore.openConfirm({
    title: t("library.rebuildSegments"),
    message: displayBookTitle(book),
    details: buildRebuildPreviewDetails(preview),
    confirmText: t("library.regenerate"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "warning",
  });
  if (!confirmed) return;

  busyBookAction.value = { bookId: book.id, action: "rebuild" };
  try {
    const streamJob = await runTtsStreamJob<{ segments?: { count?: number } }>({
      endpoint: `/books/${encodeURIComponent(book.id)}/document-v2/bootstrap/stream`,
      request: { method: "POST" },
      title: t("library.rebuildAction"),
      initialDetail: t("library.preparing", displayBookTitle(book)),
      total: 100,
      emptyBodyMessage: t("library.emptySegmentRebuildResponse"),
      errorPrefix: t("library.segmentRebuildFailed"),
      errorMessage: t("library.couldNotRebuildSegments"),
      completeDetail: t("library.refreshingLibrary"),
      progressDetail: () => t("library.rebuilding", displayBookTitle(book)),
    });
    invalidateViewerDocumentCache(book.id);
    await loadBooks();
    streamJob.finish(t("library.rebuiltSegments", streamJob.result?.segments?.count ?? 0));
    toastStore.pushToast({
      type: "success",
      message: t("library.segmentsRebuilt"),
      durationMs: 3200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("library.couldNotRebuildSegments"),
      durationMs: 4600,
    });
  } finally {
    busyBookAction.value = null;
  }
}

async function resetBookArtifacts(book: BookItem | null) {
  if (!book || isBookActionBusy(book)) return;
  closeContextMenu();
  const confirmed = await confirmStore.openConfirm({
    title: t("library.resetBookOutputs"),
    message: displayBookTitle(book),
    details: [
      t("library.keepOriginalEPUBAndCover"),
      t("library.deleteDocumentModelReaderCacheSegments"),
      t("library.keepCustomSegmentationRules"),
      t("library.rebuildDocumentModelAndSegmentsImmediately"),
    ],
    confirmText: t("settingsAppPanel.reset"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "danger",
  });
  if (!confirmed) return;

  busyBookAction.value = { bookId: book.id, action: "reset" };
  try {
    await fetchJson(
      `/books/${encodeURIComponent(book.id)}/maintenance/reset-generated`,
      { method: "POST" },
      t("library.bookResetFailed"),
    );
    invalidateViewerDocumentCache(book.id);
    await loadBooks();
    toastStore.pushToast({
      type: "success",
      message: t("library.outputsResetAndSegmentsRebuilt"),
      durationMs: 3200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("library.bookResetFailed"),
      durationMs: 4600,
    });
  } finally {
    busyBookAction.value = null;
  }
}

function handleWindowPointer() {
  hideTooltip();
  folderMenu.value = null;
  if (contextMenu.value.open) {
    closeContextMenu();
  }
  filterMenuOpen.value = false;
  sortMenuOpen.value = false;
  addMenuOpen.value = false;
}

function handleWindowKeydown(event: KeyboardEvent) {
  if (event.key === "Escape") {
    hideTooltip();
    closeContextMenu();
    filterMenuOpen.value = false;
    sortMenuOpen.value = false;
    addMenuOpen.value = false;
    metadataDialogBook.value = null;
    folderMenu.value = null;
    folderDialog.value = null;
    clearSelection();
  }
}

const contextMenuStyle = computed(() => ({
  left: `${contextMenu.value.x}px`,
  top: `${contextMenu.value.y}px`,
}));

watch(librarySection, (_, previous) => {
  if (previous) void loadBooks();
  if (!filterItems.value.some((item) => item.value === selectedFilter.value)) selectedFilter.value = "all";
  handleWindowPointer();
  metadataDialogBook.value = null;
}, { immediate: true });

watch([librarySection, currentFolderId], () => {
  clearSelection();
  folderNameDraft.value = null;
});

watch(selectedFilter, (value) => {
  window.localStorage.setItem(LIBRARY_FILTER_STORAGE_KEY, value);
});

watch(sortMode, (value) => {
  window.localStorage.setItem(LIBRARY_SORT_STORAGE_KEY, value);
});

onMounted(() => {
  scroller = scrollingAncestor(shelf.value!);
  scroller?.addEventListener("scroll", handleShelfScroll);
  resizeObserver = new ResizeObserver(measureShelf);
  resizeObserver.observe(shelf.value!);
  if (scroller) resizeObserver.observe(scroller);
  measureShelf();
  window.addEventListener("click", handleWindowPointer);
  window.addEventListener("keydown", handleWindowKeydown);
  window.addEventListener("dragover", handleWindowDragOver);
  window.addEventListener("scroll", hideTooltip, true);
  window.addEventListener("resize", hideTooltip);
  void loadBooks();
});

onUnmounted(() => {
  resizeObserver?.disconnect();
  scroller?.removeEventListener("scroll", handleShelfScroll);
  libraryStore.cancelLoad();
  metadataRequestId += 1;
  hideTooltip();
  window.removeEventListener("click", handleWindowPointer);
  window.removeEventListener("keydown", handleWindowKeydown);
  window.removeEventListener("dragover", handleWindowDragOver);
  window.cancelAnimationFrame(autoScrollFrame);
  window.removeEventListener("scroll", hideTooltip, true);
  window.removeEventListener("resize", hideTooltip);
});
</script>

<template>
  <section class="relative flex min-h-full flex-col">
    <!-- Toolbar stays reachable while the shelf scrolls; the negative margins cancel the shell's p-5. -->
    <div class="sticky -top-5 z-20 -mx-5 -mt-5 border-b border-border/60 bg-background/85 px-5 pb-3 pt-5 backdrop-blur-md">
    <div class="flex flex-wrap items-center gap-2">
      <select
        v-if="isSidebarCollapsed"
        class="h-9 rounded-md border border-border/80 bg-card px-2 text-xs font-semibold text-foreground"
        :aria-label="t('library.libraryType')"
        :title="librarySection.description"
        :value="librarySection.key"
        @change="router.push({ path: '/library', query: { tab: ($event.target as HTMLSelectElement).value } })"
      >
        <option v-for="section in LIBRARY_SECTIONS" :key="section.key" :value="section.key">{{ section.label }}</option>
      </select>
      <label class="relative block min-w-[220px] flex-1">
        <Search
          :size="15"
          class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
        />
        <input
          v-model="searchQuery"
          :placeholder="t('library.searchTitleAuthorPublisherOrISBN')"
          class="h-9 w-full rounded-md border border-border/80 bg-card pl-9 pr-3 text-xs shadow-xs outline-none transition-colors focus:border-primary"
        >
      </label>

      <div class="relative">
        <button
          type="button"
          class="inline-flex h-9 min-w-24 items-center justify-center gap-1.5 rounded-md border border-border/80 bg-card px-3 text-xs font-semibold text-soft-foreground shadow-xs transition-colors hover:bg-muted/60"
          :aria-expanded="filterMenuOpen"
          @click.stop="filterMenuOpen = !filterMenuOpen; sortMenuOpen = false; addMenuOpen = false"
        >
          <Filter :size="14" />
          <span>{{ selectedFilterItem.label }}</span>
        </button>

        <div
          v-if="filterMenuOpen"
          class="absolute left-0 top-11 z-30 w-44 overflow-hidden rounded-lg border border-border/80 bg-card p-1 shadow-lg"
          @click.stop
        >
          <button
            v-for="item in filterItems"
            :key="item.value"
            type="button"
            class="flex w-full items-center justify-between gap-3 rounded-md px-3 py-2 text-left text-sm transition-colors hover:bg-muted/60"
            :class="selectedFilter === item.value ? 'font-semibold text-primary' : 'text-soft-foreground'"
            @click="selectLibraryFilter(item.value)"
          >
            <span>{{ item.label }}</span>
            <span
              class="rounded-full px-1.5 py-0.5 text-[11px]"
              :class="selectedFilter === item.value ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground'"
            >
              {{ item.count() }}
            </span>
          </button>
        </div>
      </div>

      <div class="relative">
        <button
          type="button"
          class="inline-flex h-9 min-w-24 items-center justify-between gap-1.5 whitespace-nowrap rounded-md border border-border/80 bg-card px-2 text-xs font-semibold text-soft-foreground shadow-xs transition-colors hover:bg-muted/60"
          :aria-expanded="sortMenuOpen"
          @click.stop="sortMenuOpen = !sortMenuOpen; filterMenuOpen = false; addMenuOpen = false"
        >
          <span>{{ selectedSortItem.label }}</span>
          <ChevronDown :size="13" class="text-muted-foreground" />
        </button>

        <div
          v-if="sortMenuOpen"
          class="absolute left-0 top-11 z-30 w-28 overflow-hidden rounded-lg border border-border/80 bg-card p-1 shadow-lg"
          @click.stop
        >
          <button
            v-for="item in sortItems"
            :key="item.value"
            type="button"
            class="flex w-full items-center rounded-md px-2 py-2 text-left text-xs transition-colors hover:bg-muted/60"
            :class="sortMode === item.value ? 'font-semibold text-primary' : 'text-soft-foreground'"
            @click="selectLibrarySort(item.value)"
          >
            {{ item.label }}
          </button>
        </div>
      </div>

      <div class="inline-flex h-9 overflow-hidden rounded-md border border-border/80 bg-card p-0.5 shadow-xs">
        <button
          type="button"
          class="flex h-full w-8 items-center justify-center rounded transition-colors"
          :class="viewMode === 'grid' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted/60'"
          :title="t('library.grid')"
          @click="viewMode = 'grid'"
        >
          <Grid3X3 :size="15" />
        </button>
        <button
          type="button"
          class="flex h-full w-8 items-center justify-center rounded transition-colors"
          :class="viewMode === 'list' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted/60'"
          :title="t('library.list')"
          @click="viewMode = 'list'"
        >
          <List :size="15" />
        </button>
      </div>

      <div class="flex h-9 items-center gap-2 text-xs text-muted-foreground">
        <p class="whitespace-nowrap font-semibold tabular-nums" :title="shelfCountTitle">{{ shelfCountLabel }}</p>
        <span v-if="loading">{{ t("library.loadingLibrary") }}</span>
        <span v-else-if="progressPending">{{ t("library.calculatingProgressBooksLeft", progressPending) }}</span>
      </div>

      <div class="relative">
        <button
          type="button"
          class="inline-flex size-9 items-center justify-center rounded-md bg-primary text-primary-foreground shadow-sm transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-60"
          :disabled="loading"
          :title="t('library.addBook')"
          :aria-label="t('library.addBook')"
          aria-controls="library-add-options"
          :aria-expanded="addMenuOpen"
          @click.stop="addMenuOpen = !addMenuOpen; filterMenuOpen = false; sortMenuOpen = false; closeContextMenu()"
        >
          <BookPlus :size="16" />
        </button>
        <div
          v-if="addMenuOpen"
          id="library-add-options"
          class="absolute right-0 top-11 z-30 w-56 overflow-hidden rounded-lg border border-border/80 bg-card p-1 shadow-lg"
          @click.stop
        >
          <button
            type="button"
            class="flex w-full items-start gap-2.5 rounded-md px-3 py-2.5 text-left transition-colors hover:bg-muted/60"
            @click="addBook"
          >
            <FileText :size="16" class="mt-0.5 shrink-0 text-primary" />
            <span>
              <span class="block text-xs font-semibold text-foreground">{{ t("library.importEPUB") }}</span>
              <span class="mt-0.5 block text-[11px] text-muted-foreground">{{ t("library.addABookToProduceAudio") }}</span>
            </span>
          </button>
          <button
            type="button"
            class="flex w-full items-start gap-2.5 rounded-md px-3 py-2.5 text-left transition-colors hover:bg-muted/60"
            @click="importAudiobook"
          >
            <Headphones :size="16" class="mt-0.5 shrink-0 text-primary" />
            <span>
              <span class="block text-xs font-semibold text-foreground">{{ t("library.importPackage") }}</span>
              <span class="mt-0.5 block text-[11px] text-muted-foreground">{{ t("library.importAFinishedAudiobook") }}</span>
            </span>
          </button>
          <button
            v-if="isStudio"
            type="button"
            class="flex w-full items-start gap-2.5 rounded-md px-3 py-2.5 text-left transition-colors hover:bg-muted/60 disabled:opacity-50"
            :disabled="publishingReadio"
            @click="publishReadioLibrary"
          >
            <Headphones :size="16" class="mt-0.5 shrink-0 text-primary" />
            <span>
              <span class="block text-xs font-semibold text-foreground">{{ t("library.publishReadioLibrary") }}</span>
              <span class="mt-0.5 block text-[11px] text-muted-foreground">{{ selectedIds.size ? t("library.selectedBooks", selectedIds.size) : t("library.allBooks") }}{{ t("library.updateChangedBooksOnly") }}</span>
            </span>
          </button>
        </div>
      </div>
      <ListeningSyncButton />
    </div>

    <div v-if="readioPublishResult" class="mt-3 rounded-lg border border-border p-3 text-xs text-soft-foreground" role="status">
      <p>{{ t("library.publishSummary", readioPublishResult.counts.published, readioPublishResult.counts.skipped, readioPublishResult.counts.failed) }}</p>
      <ul v-if="readioPublishResult.counts.failed" class="mt-2 space-y-1 text-red-500">
        <li v-for="book in readioPublishResult.books.filter(item => item.status === 'failed')" :key="book.book_id">{{ book.book_id }}: {{ book.ui ? translateMessage(book.ui) : book.error }}</li>
      </ul>
    </div>

    <div
      v-if="currentFolderId || selectedIds.size"
      class="mt-3 flex min-h-9 flex-wrap items-center gap-2"
    >
      <template v-if="currentFolderId">
        <button
          type="button"
          class="inline-flex h-8 items-center gap-1 rounded-md px-2 text-xs font-semibold text-soft-foreground transition-colors hover:bg-muted"
          :class="dragging?.bookIds.length ? 'ring-1 ring-dashed ring-primary' : ''"
          :title="t('library.toLibraryDropBooksHereTo')"
          @click="closeFolder"
          @dragover.prevent
          @drop.prevent="dropOutOfFolder"
        >
          <ChevronLeft :size="15" />
          {{ t("sidebarNav.library") }}
        </button>
        <span class="text-muted-foreground">/</span>
        <input
          v-if="currentFolder && folderNameDraft !== null"
          ref="folderNameInput"
          v-model="folderNameDraft"
          class="h-8 min-w-0 flex-1 rounded-md border border-primary bg-card px-2 text-sm font-bold text-foreground outline-none"
          :aria-label="t('libraryFolderDialog.folderName')"
          @keydown.enter.prevent="commitFolderName"
          @keydown.esc.stop.prevent="folderNameDraft = null"
          @blur="commitFolderName"
        >
        <h2
          v-else
          class="min-w-0 truncate rounded-md px-1.5 py-1 text-sm font-bold text-foreground"
          :class="currentFolder ? 'cursor-text hover:bg-muted' : ''"
          :title="currentFolder ? t('library.doubleClickToRename') : undefined"
          @dblclick="startFolderRename"
        >
          {{ currentFolder?.name ?? t("library.folderNotFound") }}
        </h2>
      </template>
      <div
        v-if="selectedIds.size"
        class="ml-auto inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/5 px-2 py-1 text-xs"
      >
        <span class="px-1 font-semibold tabular-nums text-primary">{{ t("library.selectionCount", selectedIds.size) }}</span>
        <button type="button" class="rounded px-2 py-1 text-soft-foreground hover:bg-muted" @click="openMoveDialog([...selectedIds])">
          {{ t("library.moveToFolder") }}
        </button>
        <button
          v-if="currentFolderId"
          type="button"
          class="rounded px-2 py-1 text-soft-foreground hover:bg-muted"
          @click="removeFromFolder([...selectedIds])"
        >
          {{ t("library.removeFromFolder") }}
        </button>
        <button type="button" class="rounded px-2 py-1 text-muted-foreground hover:bg-muted" @click="clearSelection">
          {{ t("voiceSourceTestTab.deselect") }}
        </button>
      </div>
    </div>
    </div>

    <div class="mt-5 min-h-0 flex-1 pr-2">
      <div ref="shelf" class="space-y-5 pb-4 [overflow-anchor:none]">
        <div
          v-if="errorMessage"
          class="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive"
        >
          {{ errorMessage }}
        </div>

        <div
          v-if="shelfEntries.length && viewMode === 'grid'"
          class="relative"
          :style="{ height: `${shelfHeight}px` }"
        >
          <div
            v-for="{ entry, index } in renderedEntries"
            :key="entry.key"
            class="absolute"
            :style="cardStyle(index)"
            :class="dragging?.entryKey === entry.key || (entry.kind === 'book' && dragging?.bookIds.includes(entry.book.id)) ? 'opacity-50' : ''"
            :draggable="!loading"
            @dragstart="startEntryDrag($event, entry)"
            @dragend="endDrag"
            @dragover="handleEntryDragOver($event, entry, 'x')"
            @dragleave="handleEntryDragLeave($event, entry)"
            @drop.prevent="handleEntryDrop(entry)"
          >
            <div
              v-if="dropZoneOf(entry) === 'before' || dropZoneOf(entry) === 'after'"
              class="pointer-events-none absolute inset-y-0 z-10 w-1 rounded-full bg-primary"
              :class="dropZoneOf(entry) === 'before' ? '-left-3' : '-right-3'"
            />
            <LibraryFolderTile
              v-if="entry.kind === 'folder'"
              :folder="entry.folder"
              :books="entry.books"
              :title-of="displayBookTitle"
              :hide-visual-assets="hideVisualAssets"
              :drop-target="dropZoneOf(entry) === 'into'"
              @open="openFolder(entry.folder.id)"
              @menu="openFolderMenu($event, entry.folder)"
            />
            <LibraryBookCard
              v-else
              :book="entry.book"
              :title="displayBookTitle(entry.book)"
              :hide-visual-assets="hideVisualAssets"
              :selected="selectedIds.has(entry.book.id) || dropZoneOf(entry) === 'merge'"
              :progress-always-visible="progressAlwaysVisible"
              @open="handleBookClick($event, entry.book)"
              @menu="openContextMenu($event, entry.book)"
            />
          </div>
        </div>

        <div
          v-else-if="shelfEntries.length"
          class="relative overflow-hidden rounded-xl border border-border/80 bg-card shadow-xs"
          :style="{ height: `${shelfHeight + 2}px` }"
        >
          <div
            v-for="{ entry, index } in renderedEntries"
            :key="`row-${entry.key}`"
            class="absolute inset-x-0 border-b border-border/70"
            :style="{ top: `${index * rowHeight}px`, height: `${rowHeight}px` }"
            :class="[
              dropZoneOf(entry) === 'before' ? 'shadow-[inset_0_2px_0_var(--primary)]' : '',
              dropZoneOf(entry) === 'after' ? 'shadow-[inset_0_-2px_0_var(--primary)]' : '',
              dropZoneOf(entry) === 'into' || dropZoneOf(entry) === 'merge' ? 'bg-primary/10' : '',
            ]"
            :draggable="!loading"
            @dragstart="startEntryDrag($event, entry)"
            @dragend="endDrag"
            @dragover="handleEntryDragOver($event, entry, 'y')"
            @dragleave="handleEntryDragLeave($event, entry)"
            @drop.prevent="handleEntryDrop(entry)"
          >
            <button
              v-if="entry.kind === 'folder'"
              type="button"
              class="flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-muted/60"
              @click="openFolder(entry.folder.id)"
              @contextmenu.prevent="openFolderMenu($event, entry.folder)"
            >
              <div class="flex h-14 w-10 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
                <Folder :size="18" />
              </div>
              <p class="min-w-0 flex-1 truncate text-sm font-bold text-foreground">{{ entry.folder.name }}</p>
              <p class="text-xs tabular-nums text-muted-foreground">{{ t("libraryFolderTile.books", entry.books.length) }}</p>
            </button>
            <a
              v-else
              :href="`#/viewer/${entry.book.id}`"
              class="flex items-center gap-3 px-3 py-2 hover:bg-muted/60"
              :class="selectedIds.has(entry.book.id) ? 'bg-primary/10' : ''"
              draggable="false"
              @click.prevent="handleBookClick($event, entry.book)"
              @contextmenu="openContextMenu($event, entry.book)"
              @focus="showTooltip($event, displayBookTitle(entry.book))"
              @blur="hideTooltip"
            >
              <div class="relative h-14 w-10 shrink-0 overflow-hidden rounded-md bg-muted">
                <img
                  v-if="entry.book.metadata?.cover_image && !hideVisualAssets"
                  :src="coverUrl(entry.book)"
                  :alt="displayBookTitle(entry.book)"
                  loading="lazy"
                  decoding="async"
                  class="size-full object-contain"
                >
                <LibraryTextCover v-else :book="entry.book" :title="displayBookTitle(entry.book)" compact />
                <div
                  v-if="entry.book.favorite"
                  class="absolute bottom-1 right-1 flex size-5 items-center justify-center text-amber-400 drop-shadow-[0_1px_2px_rgba(0,0,0,0.55)]"
                  :title="t('libraryBookCard.favorites')"
                >
                  <Star :size="13" fill="currentColor" />
                </div>
              </div>
              <div class="min-w-0 flex-1">
                <p
                  class="truncate text-sm font-bold text-foreground"
                  @mouseenter="showTooltip($event, displayBookTitle(entry.book))"
                  @mouseleave="hideTooltip"
                >{{ displayBookTitle(entry.book) }}</p>
                <p v-if="entry.book.metadata?.author" class="truncate text-xs text-muted-foreground">{{ entry.book.metadata.author }}</p>
              </div>
              <LibraryProgressBar :book="entry.book" show-label class="w-72 shrink-0" />
            </a>
          </div>
        </div>

        <div
          v-else-if="!loading"
          class="flex min-h-[320px] flex-col items-center justify-center rounded-xl border border-dashed border-border/80 bg-card/60 text-center text-sm text-muted-foreground"
        >
          <template v-if="progressPending && !['all', 'favorite'].includes(selectedFilter)">
            <p>{{ t("library.checkingForMatchingBooks") }}</p>
          </template>
          <template v-else-if="currentFolderId">
            <p class="font-semibold text-soft-foreground">{{ t("library.noBooksInThisFolder") }}</p>
            <p class="mt-1">{{ t("library.dragBooksHereOrRightClick") }}</p>
          </template>
          <template v-else>
            <p class="font-semibold text-soft-foreground">{{ t("library.noBooksToDisplay") }}</p>
            <p class="mt-1">{{ t("library.changeSearchOrFiltersOrAdd") }}</p>
          </template>
        </div>
      </div>
    </div>

    <div
      v-if="contextMenu.open && contextMenu.book"
      ref="contextMenuEl"
      class="fixed z-50 min-w-52 overflow-hidden rounded-md border border-border bg-card p-1 shadow-lg"
      :style="contextMenuStyle"
      @click.stop
      @contextmenu.prevent
    >
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted"
        @click="showMetadata(contextMenu.book)"
      >
        {{ t("library.details") }}
      </button>
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted"
        @click="toggleFavorite(contextMenu.book)"
      >
        {{ contextMenu.book.favorite ? t("library.removeFavorite") : t("library.addFavorite") }}
      </button>
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted"
        @click="openMoveDialog(actionBookIds(contextMenu.book))"
      >{{ t("library.moveToFolder") }}{{ actionBookIds(contextMenu.book).length > 1 ? t("library.bookCount", actionBookIds(contextMenu.book).length) : '' }}
      </button>
      <button
        v-if="folderByBook.has(contextMenu.book.id)"
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted"
        @click="removeFromFolder(actionBookIds(contextMenu.book))"
      >
        {{ t("library.removeFromFolder") }}
      </button>
      <button
        v-if="contextMenu.book.can_produce"
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isBookActionBusy(contextMenu.book)"
        @click="openProjectFolder(contextMenu.book)"
      >
        {{ t("library.openProjectFolder") }}
      </button>
      <div class="my-1 border-t border-border/60" />
      <button
        v-if="contextMenu.book.can_produce"
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isBookActionBusy(contextMenu.book)"
        @click="regenerateSegments(contextMenu.book)"
      >
        {{ t("library.rebuildAction") }}
      </button>
      <button
        v-if="contextMenu.book.can_produce"
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-warning transition-colors hover:bg-warning-soft disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="isBookActionBusy(contextMenu.book)"
        @click="resetBookArtifacts(contextMenu.book)"
      >
        {{ t("library.resetAll") }}
      </button>
      <div class="my-1 border-t border-border/60" />
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-destructive transition-colors hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-50"
        :disabled="deleting || isBookActionBusy(contextMenu.book)"
        @click="confirmDeleteBook(contextMenu.book)"
      >
        {{ t("library.delete") }}
      </button>
    </div>

    <div
      v-if="folderMenu"
      ref="folderMenuEl"
      class="fixed z-50 min-w-40 overflow-hidden rounded-md border border-border bg-card p-1 shadow-lg"
      :style="{ left: `${folderMenu.x}px`, top: `${folderMenu.y}px` }"
      @click.stop
      @contextmenu.prevent
    >
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-soft-foreground transition-colors hover:bg-muted"
        @click="openRenameDialog(folderMenu.folder)"
      >
        {{ t("library.rename") }}
      </button>
      <button
        class="flex w-full items-center rounded px-3 py-2 text-left text-sm text-destructive transition-colors hover:bg-destructive-soft"
        @click="confirmDeleteFolder(folderMenu.folder)"
      >
        {{ t("library.deleteFolderAction") }}
      </button>
    </div>

    <LibraryFolderDialog
      v-if="folderDialog"
      :mode="folderDialog.mode"
      :folders="folders"
      :book-count="folderDialog.bookIds.length"
      :current-folder-id="currentFolderId"
      :initial-name="folderDialog.folder?.name"
      @pick="handleFolderPick"
      @create="handleFolderCreate"
      @rename="handleFolderRename"
      @close="folderDialog = null"
    />

    <LibraryMetadataDialog
      v-if="metadataDialogBook"
      :book="metadataDialogBook"
      :title="displayBookTitle(metadataDialogBook)"
      :voice-percent="voiceProgressPercent(metadataDialogBook)"
      :segmentation="metadataSegmentation"
      :loading="metadataSegmentationLoading"
      @close="metadataDialogBook = null"
    />

  </section>
</template>
