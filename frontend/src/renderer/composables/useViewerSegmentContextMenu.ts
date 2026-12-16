import { t } from "../i18n";
import { computed, nextTick, ref, type Ref } from "vue";
import { fetchJson, scrapCategoryLabels, type ScrapCategory, type ViewerScrap } from "../lib/api";
import { normalizeViewerSegmentNo, type ReaderSegmentLocation } from "../lib/readerLocation";
import type { ToastType } from "../store/toastStore";
import type { TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";

export type ViewerSegmentContextMenuPayload = {
  segmentNo: number;
  segmentUid: string | null;
  text: string;
  x: number;
  y: number;
};

export type ViewerSegmentContextSpeakerOption = {
  speakerKey: string;
  name: string;
};

type SegmentContextMenuRef = {
  rootElement: HTMLElement | null;
};

type ContextSegmentLocation = ReaderSegmentLocation & { segmentUid: string };

type ToastStoreLike = {
  pushToast: (input: { type?: ToastType; message: string; durationMs?: number }) => string;
};

type PlaybackStoreLike = {
  canPlaySegment: (segmentNo: number) => boolean;
  playSegmentFromStart: (segmentNo: number) => Promise<void>;
};

type UseViewerSegmentContextMenuOptions = {
  bookId: Ref<string>;
  canProduce: Ref<boolean>;
  selectedTtsSegment: Ref<TtsSegmentViewItem | null>;
  segmentLocationByNo: Ref<Map<number, ReaderSegmentLocation>>;
  savingSpeakerLabel: Ref<boolean>;
  generatingSelectedTtsSegment: Ref<boolean>;
  toastStore: ToastStoreLike;
  playbackStore: PlaybackStoreLike;
  applySpeakerLabel: (segmentNo: number, speakerKey: string) => Promise<unknown>;
  findScrapBySegmentUid: (segmentUid: string) => ViewerScrap | null;
  saveScrap: (segmentUid: string, text: string, category: ScrapCategory) => Promise<void>;
  removeScrap: (scrapId: string) => Promise<void>;
  findSegmentText: (segmentNo: number) => string;
  generateSelectedTtsSegment: (input: { segmentNo: number; segmentUid: string | null; useRandomSeed: boolean }) => Promise<void>;
  resolveSegment: (segmentNo: number) => TtsSegmentViewItem | null;
  resolveSegmentLocationByUid: (segmentUid: string | null | undefined) => ReaderSegmentLocation | null;
  selectSegment: (segmentNo: number) => void;
  setSelectedSegmentNo: (segmentNo: number | null) => void;
};

const CONTEXT_MENU_VIEWPORT_MARGIN = 12;

function clampContextMenuPosition(x: number, y: number, menuElement: HTMLElement | null) {
  if (!menuElement) {
    return { x, y };
  }
  const rect = menuElement.getBoundingClientRect();
  const maxX = Math.max(CONTEXT_MENU_VIEWPORT_MARGIN, window.innerWidth - rect.width - CONTEXT_MENU_VIEWPORT_MARGIN);
  const maxY = Math.max(CONTEXT_MENU_VIEWPORT_MARGIN, window.innerHeight - rect.height - CONTEXT_MENU_VIEWPORT_MARGIN);
  return {
    x: Math.min(Math.max(CONTEXT_MENU_VIEWPORT_MARGIN, x), maxX),
    y: Math.min(Math.max(CONTEXT_MENU_VIEWPORT_MARGIN, y), maxY),
  };
}

export function useViewerSegmentContextMenu(options: UseViewerSegmentContextMenuOptions) {
  const segmentContextMenu = ref<ViewerSegmentContextMenuPayload | null>(null);
  const segmentContextMenuRef = ref<SegmentContextMenuRef | null>(null);
  const contextSpeakerOptions = ref<ViewerSegmentContextSpeakerOption[]>([]);
  const loadingContextSpeakers = ref(false);

  async function loadContextSpeakerOptions() {
    if (!options.canProduce.value || !options.bookId.value || loadingContextSpeakers.value) return;
    loadingContextSpeakers.value = true;
    try {
      const payload = await fetchJson<{
        items?: Array<{ speaker_key?: string | null; name?: string | null }>;
      }>(
        `/books/${encodeURIComponent(options.bookId.value)}/character-cast`,
        undefined,
        t("productionCharacterCast.couldNotLoadCastSettings"),
      );
      const items = payload.items ?? [];
      contextSpeakerOptions.value = items
        .map((item, index) => {
          const speakerKey = String(item.speaker_key || "").trim();
          if (!speakerKey) return null;
          const fallbackName = speakerKey === "narrator" ? t("productionCharacterCast.narrator") : t("productionCharacterCast.character", index + 1);
          return {
            speakerKey,
            name: String(item.name || fallbackName).trim() || fallbackName,
          };
        })
        .filter((item): item is ViewerSegmentContextSpeakerOption => item !== null);
    } catch (error) {
      console.error(error);
      contextSpeakerOptions.value = [];
      options.toastStore.pushToast({
        type: "error",
        message: t("segmentContextMenu.couldNotLoadSpeakers"),
        durationMs: 2600,
      });
    } finally {
      loadingContextSpeakers.value = false;
    }
  }

  const contextSegment = computed(() => {
    const menu = segmentContextMenu.value;
    if (!menu) return null;
    const selected = options.selectedTtsSegment.value;
    return selected?.segment_no === menu.segmentNo ? selected : options.resolveSegment(menu.segmentNo);
  });

  const contextSpeakerKey = computed(() => {
    const segment = contextSegment.value;
    return String(segment?.speaker_key || segment?.speaker || "").trim();
  });

  const canPlayContextSegment = computed(() => {
    const menu = segmentContextMenu.value;
    return Boolean(menu && options.playbackStore.canPlaySegment(menu.segmentNo));
  });

  const contextPlayButtonTitle = computed(() => {
    if (canPlayContextSegment.value) return t("segmentContextMenu.playAudio");
    return t("segmentContextMenu.noPlaybackIntervalForThisSegment");
  });

  function openSegmentContextMenu(payload: ViewerSegmentContextMenuPayload) {
    const normalizedSegmentNo = normalizeViewerSegmentNo(payload.segmentNo);
    if (normalizedSegmentNo === null) return;
    segmentContextMenu.value = {
      ...payload,
      segmentNo: normalizedSegmentNo,
      text: options.findSegmentText(normalizedSegmentNo) || payload.text,
    };
    void nextTick(() => {
      if (!segmentContextMenu.value) return;
      const position = clampContextMenuPosition(
        payload.x,
        payload.y,
        segmentContextMenuRef.value?.rootElement ?? null,
      );
      segmentContextMenu.value = {
        ...segmentContextMenu.value,
        x: position.x,
        y: position.y,
      };
    });
    void loadContextSpeakerOptions();
  }

  function closeSegmentContextMenu() {
    segmentContextMenu.value = null;
  }

  function resolveContextSegmentLocation(): ContextSegmentLocation | null {
    const menu = segmentContextMenu.value;
    if (!menu) return null;
    const segmentUid = String(menu.segmentUid || "").trim();
    const location = segmentUid
      ? options.resolveSegmentLocationByUid(segmentUid)
      : options.segmentLocationByNo.value.get(menu.segmentNo) ?? null;
    const resolvedSegmentUid = String(location?.segmentUid || segmentUid).trim();
    if (!location || !resolvedSegmentUid) return null;
    return {
      ...location,
      segmentUid: resolvedSegmentUid,
    };
  }

  function contextScrap() {
    const location = resolveContextSegmentLocation();
    return location ? options.findScrapBySegmentUid(location.segmentUid) : null;
  }

  async function copyContextSegmentText() {
    const menu = segmentContextMenu.value;
    if (!menu) return;
    try {
      await navigator.clipboard.writeText(menu.text);
      options.toastStore.pushToast({
        type: "success",
        message: t("segmentContextMenu.copiedSegmentText", menu.segmentNo),
        durationMs: 2200,
      });
    } catch (error) {
      console.error(error);
      options.toastStore.pushToast({
        type: "error",
        message: t("segmentContextMenu.copyFailed"),
        durationMs: 2600,
      });
    } finally {
      closeSegmentContextMenu();
    }
  }

  async function playContextSegment() {
    const menu = segmentContextMenu.value;
    if (!menu || !canPlayContextSegment.value) return;
    const segmentNo = menu.segmentNo;
    closeSegmentContextMenu();
    options.selectSegment(segmentNo);
    await nextTick();
    await options.playbackStore.playSegmentFromStart(segmentNo);
  }

  async function regenerateContextSegment(useRandomSeed: boolean) {
    const menu = segmentContextMenu.value;
    if (!menu) return;
    const segmentNo = menu.segmentNo;
    closeSegmentContextMenu();
    options.setSelectedSegmentNo(segmentNo);
    await options.generateSelectedTtsSegment({ segmentNo, segmentUid: menu.segmentUid, useRandomSeed });
  }

  async function applyContextSpeakerLabel(speakerKey: string) {
    const menu = segmentContextMenu.value;
    const normalizedSpeakerKey = String(speakerKey || "").trim();
    if (!menu || !normalizedSpeakerKey || options.savingSpeakerLabel.value || !options.bookId.value) return;

    const segmentNo = menu.segmentNo;
    if (contextSpeakerKey.value === normalizedSpeakerKey) {
      closeSegmentContextMenu();
      return;
    }

    try {
      await options.applySpeakerLabel(segmentNo, normalizedSpeakerKey);
    } finally {
      closeSegmentContextMenu();
    }
  }

  /** Scraps the sentence under the menu, or moves an existing scrap to [category]. */
  async function scrapContextSegment(category: ScrapCategory) {
    const menu = segmentContextMenu.value;
    const location = resolveContextSegmentLocation();
    closeSegmentContextMenu();
    if (!menu || !location) {
      options.toastStore.pushToast({ type: "error", message: t("segmentContextMenu.couldNotLocateSentenceToClip"), durationMs: 2600 });
      return;
    }
    try {
      await options.saveScrap(location.segmentUid, menu.text, category);
      options.toastStore.pushToast({ type: "success", message: t("segmentContextMenu.clipped", scrapCategoryLabels[category]), durationMs: 2000 });
    } catch (error) {
      console.error(error);
      options.toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : t("segmentContextMenu.clipFailed"), durationMs: 2600 });
    }
  }

  async function unscrapContextSegment() {
    const scrap = contextScrap();
    closeSegmentContextMenu();
    if (!scrap) return;
    try {
      await options.removeScrap(scrap.id);
      options.toastStore.pushToast({ type: "success", message: t("segmentContextMenu.clipRemoved"), durationMs: 1800 });
    } catch (error) {
      console.error(error);
      options.toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : t("marks.clipRemovalFailed"), durationMs: 2600 });
    }
  }

  return {
    canPlayContextSegment,
    closeSegmentContextMenu,
    contextPlayButtonTitle,
    contextSpeakerKey,
    contextSpeakerOptions,
    copyContextSegmentText,
    applyContextSpeakerLabel,
    contextScrap,
    loadingContextSpeakers,
    openSegmentContextMenu,
    playContextSegment,
    regenerateContextSegment,
    segmentContextMenu,
    segmentContextMenuRef,
    scrapContextSegment,
    unscrapContextSegment,
  };
}
