import { computed, ref, watch, type Ref } from "vue";
import {
  deleteViewerScrap,
  getViewerScraps,
  saveViewerScrap,
  updateViewerScrap,
  type ScrapCategory,
  type ViewerScrap,
} from "../lib/api";
import { loadListeningState, syncListeningState, syncRevision } from "../lib/listeningState";

/** Scraps of the open book, shared with packages on other PCs and Readio through listening sync. */
export function useViewerScraps(options: { bookId: Ref<string> }) {
  const scraps = ref<ViewerScrap[]>([]);
  const loadingScraps = ref(false);

  const scrappedSegmentUids = computed(() => new Set(scraps.value.map((item) => item.segment_uid)));

  function findScrapBySegmentUid(segmentUid: string) {
    return scraps.value.find((item) => item.segment_uid === segmentUid) ?? null;
  }

  async function loadScraps() {
    const bookId = options.bookId.value;
    if (!bookId) {
      scraps.value = [];
      return;
    }
    loadingScraps.value = true;
    try {
      await loadListeningState(bookId);
      const payload = await getViewerScraps(bookId);
      if (options.bookId.value === bookId) scraps.value = payload.items;
    } finally {
      loadingScraps.value = false;
    }
  }

  async function saveScrap(segmentUid: string, text: string, category: ScrapCategory) {
    const response = await saveViewerScrap(options.bookId.value, { segment_uid: segmentUid, text, category });
    scraps.value = response.items;
    void syncListeningState();
  }

  async function updateScrap(scrapId: string, category: ScrapCategory, note: string) {
    scraps.value = (await updateViewerScrap(options.bookId.value, scrapId, category, note)).items;
    void syncListeningState();
  }

  async function removeScrap(scrapId: string) {
    scraps.value = (await deleteViewerScrap(options.bookId.value, scrapId)).items;
    void syncListeningState();
  }

  watch(() => options.bookId.value, () => { void loadScraps(); }, { immediate: true });
  watch(syncRevision, () => { void loadScraps(); });

  return { scraps, scrappedSegmentUids, loadingScraps, findScrapBySegmentUid, saveScrap, updateScrap, removeScrap };
}
