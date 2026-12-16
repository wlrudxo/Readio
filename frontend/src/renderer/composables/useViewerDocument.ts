import { t } from "../i18n";
import { reactive, ref, shallowRef, watch, type ComputedRef } from "vue";
import { fetchJson } from "../lib/api";
import { useViewerSettingsStore } from "../store/viewerSettingsStore";
import type { ReaderDocumentPayload, ViewerBook } from "../types/viewer";

type UseViewerDocumentOptions = {
  bookId: ComputedRef<string>;
  enabled: ComputedRef<boolean>;
};

const pendingDocumentRequests = new Map<string, Promise<ReaderDocumentPayload>>();
const allDocumentsInvalidationRevision = ref(0);
const documentInvalidationRevisions = reactive(new Map<string, number>());

function normalizeBookId(value: string) {
  return String(value || "").trim();
}

function documentInvalidationToken(bookId: string) {
  return `${allDocumentsInvalidationRevision.value}:${documentInvalidationRevisions.get(bookId) ?? 0}`;
}

export function invalidateViewerDocumentCache(bookId?: string) {
  const normalizedBookId = normalizeBookId(bookId ?? "");
  if (!normalizedBookId) {
    allDocumentsInvalidationRevision.value += 1;
    documentInvalidationRevisions.clear();
    return;
  }
  documentInvalidationRevisions.set(
    normalizedBookId,
    (documentInvalidationRevisions.get(normalizedBookId) ?? 0) + 1,
  );
}

async function fetchViewerDocument(bookId: string, invalidationToken: string) {
  const normalizedBookId = normalizeBookId(bookId);
  const requestKey = JSON.stringify([normalizedBookId, invalidationToken]);
  const existingRequest = pendingDocumentRequests.get(requestKey);
  if (existingRequest) {
    return await existingRequest;
  }

  const request = fetchJson<ReaderDocumentPayload>(
    `/books/${encodeURIComponent(normalizedBookId)}/viewer/document`,
    undefined,
    t("document.couldNotLoadText"),
  );
  pendingDocumentRequests.set(requestKey, request);
  try {
    return await request;
  } finally {
    pendingDocumentRequests.delete(requestKey);
  }
}

export function useViewerDocument(options: UseViewerDocumentOptions) {
  // Viewer documents contain large immutable HTML and index trees. Only the
  // top-level payload is replaced, so deep proxying adds work without adding
  // useful reactivity.
  const documentPayload = shallowRef<ReaderDocumentPayload | null>(null);
  const book = shallowRef<ViewerBook | null>(null);
  const loadingDocument = ref(false);
  const documentError = ref("");

  async function loadDocument() {
    const normalizedBookId = normalizeBookId(options.bookId.value);
    if (!normalizedBookId || !options.enabled.value) {
      documentPayload.value = null;
      book.value = null;
      documentError.value = "";
      loadingDocument.value = false;
      return;
    }

    if (documentPayload.value?.book.id !== normalizedBookId) documentPayload.value = null;
    if (book.value?.id !== normalizedBookId) book.value = null;
    loadingDocument.value = !documentPayload.value;
    documentError.value = "";
    const invalidationToken = documentInvalidationToken(normalizedBookId);
    try {
      // Project capabilities must remain available when the snapshot needs repair.
      const metadata = await fetchJson<ViewerBook>(`/books/${encodeURIComponent(normalizedBookId)}`);
      if (options.bookId.value !== normalizedBookId || documentInvalidationToken(normalizedBookId) !== invalidationToken) return;
      book.value = metadata;
      await useViewerSettingsStore().setBookContext(normalizedBookId);
      const payload = await fetchViewerDocument(normalizedBookId, invalidationToken);
      if (
        normalizeBookId(options.bookId.value) !== normalizedBookId
        || !options.enabled.value
        || documentInvalidationToken(normalizedBookId) !== invalidationToken
      ) {
        return;
      }
      documentPayload.value = payload;
    } catch (error) {
      if (
        normalizeBookId(options.bookId.value) !== normalizedBookId
        || documentInvalidationToken(normalizedBookId) !== invalidationToken
      ) {
        return;
      }
      console.error(error);
      documentPayload.value = null;
      documentError.value = error instanceof Error
        ? error.message
        : t("document.couldNotLoadSingleDocumentView");
    } finally {
      if (
        normalizeBookId(options.bookId.value) === normalizedBookId
        && documentInvalidationToken(normalizedBookId) === invalidationToken
      ) {
        loadingDocument.value = false;
      }
    }
  }

  async function invalidateDocumentCache() {
    const normalizedBookId = normalizeBookId(options.bookId.value);
    if (!normalizedBookId) return;
    documentPayload.value = null;
    invalidateViewerDocumentCache(normalizedBookId);
    await loadDocument();
  }

  watch(
    () => [
      options.bookId.value,
      options.enabled.value,
      documentInvalidationToken(normalizeBookId(options.bookId.value)),
    ] as const,
    () => {
      void loadDocument();
    },
    { immediate: true },
  );

  return {
    book,
    documentPayload,
    documentError,
    loadingDocument,
    invalidateDocumentCache,
    loadDocument,
  };
}
