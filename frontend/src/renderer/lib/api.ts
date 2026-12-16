import { t, translateMessage, type UiMessage } from "../i18n";
export const API_BASE = "http://127.0.0.1:8710";

type ApiErrorPayload = {
  ui?: UiMessage;
  detail?: string | { ui?: UiMessage; message?: string; [key: string]: unknown };
};

export function apiUrl(path: string) {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE}${normalizedPath}`;
}

export async function extractApiError(response: Response, fallbackMessage: string) {
  try {
    const payload = (await response.json()) as ApiErrorPayload;
    if (payload.ui) return translateMessage(payload.ui);
    if (typeof payload.detail === "object" && payload.detail?.ui) return translateMessage(payload.detail.ui);
    if (typeof payload.detail === "string" && payload.detail) {
      return payload.detail;
    }
    if (payload.detail && typeof payload.detail === "object" && typeof payload.detail.message === "string") {
      return payload.detail.message;
    }
  } catch {
    // Keep the fallback when the response body is not JSON.
  }
  return fallbackMessage;
}

export async function fetchJson<T>(
  path: string,
  init?: RequestInit,
  fallbackMessage?: string,
): Promise<T> {
  const response = await fetch(apiUrl(path), init);
  if (!response.ok) {
    throw new Error(await extractApiError(response, fallbackMessage ?? t("app.requestFailed", response.status)));
  }
  return (await response.json()) as T;
}

export type AppConfigProductionDefaults = {
  includeUnprocessed: boolean;
  includeNeedsRegen: boolean;
  includeVoiceChanged: boolean;
  includeTtsChanged: boolean;
  includeCharacterChanged: boolean;
  includeGenerationSettingsChanged: boolean;
  forceFullRange: boolean;
};

export type AppConfigPlayerMode = "segment" | "continuous";
export type AppConfigTimeDisplayMode = "elapsed" | "remaining";
export type AppConfigPlaybackMode = "single" | "continue" | "repeat";

export type AppConfigPlayerSettings = {
  mode: AppConfigPlayerMode;
  playbackRate: number;
  volume: number;
  playbackMode: AppConfigPlaybackMode;
  timeDisplayMode: AppConfigTimeDisplayMode;
};

export type AppConfig = {
  schema_version: number;
  configured?: boolean;
  app_settings: unknown;
  viewer_settings: unknown;
  production_defaults: AppConfigProductionDefaults;
  player: AppConfigPlayerSettings;
};

export type PlaybackItem = {
  segment_uid: string;
  segment_no: number | null;
  chapter_uid?: string | null;
  chapter_index?: number | null;
  chapter_title?: string | null;
  chapter_href?: string | null;
  content_kind?: string | null;
  text_kind?: string | null;
  text: string;
  tts_text?: string | null;
  path?: string | null;
  block_index?: number | null;
  sentence_index?: number | null;
  text_start?: number | null;
  text_end?: number | null;
  speaker?: string | null;
  speaker_key?: string | null;
  speaker_label?: string | null;
  speaker_name?: string | null;
  voice_label?: string | null;
  ref_audio?: string | null;
  skip_tts?: boolean;
  pause_ms?: number | null;
  generated?: boolean;
  has_audio?: boolean;
  has_segment_audio?: boolean;
  playable?: boolean;
  unplayable_reason?: string | null;
  duration_ms?: number | null;
  audio_segment_path?: string | null;
  audio_url?: string | null;
  stale?: boolean;
  needs_regen?: boolean;
  status_category?: string | null;
  status_label?: string | null;
  status_tone?: string | null;
  start_ms?: number | null;
  end_ms?: number | null;
  lead_in_ms?: number | null;
  chapter?: {
    index?: number | null;
    title?: string | null;
    path?: string | null;
    start_segment_no?: number | null;
    end_segment_no?: number | null;
    progress?: number | null;
    progress_label?: string | null;
  } | null;
  document?: {
    start_segment_no?: number | null;
    end_segment_no?: number | null;
    progress?: number | null;
    progress_label?: string | null;
  } | null;
};

export type ChapterSegmentRange = {
  chapter_uid: string;
  chapter_index?: number | null;
  chapter_title?: string | null;
  chapter_href?: string | null;
  start_segment_no: number;
  end_segment_no: number;
  segment_count: number;
  skip_tts_count?: number;
  audio_required_count?: number;
  generated_audio_count?: number;
  missing_audio_count?: number;
  blocked_count?: number;
  needs_regen_count?: number;
  settings_changed_count?: number;
  export_ready?: boolean;
  export_block_reason?: string | null;
};

export type GeneratedAudioSummary = {
  generated_audio_count: number;
  duration_missing_count: number;
  total_duration_ms: number;
};

export type AudioManifestItem = {
  segment_no: number;
  segment_uid: string;
  start_ms: number;
  end_ms: number;
  duration_ms: number;
  skip_tts: boolean;
};

export type AudioPlaybackMedia = {
  media_uid: string;
  chapter_uid: string;
  chapter_index: number;
  chapter_title: string;
  chapter_start_ms: number;
  duration_ms: number;
  lead_in_ms: number;
  revision: string;
  audio_url: string;
  items: AudioManifestItem[];
};

export type AudioPlaybackManifest = {
  book_id: string;
  source_kind: "project" | "package";
  media: AudioPlaybackMedia[];
};

export function getAudioPlayback(bookId: string) {
  return fetchJson<AudioPlaybackManifest>(`/books/${encodeURIComponent(bookId)}/playback`);
}

let cachedAppConfig: AppConfig | null = null;
let appConfigSaveRevision = 0;
let appConfigLoadPromise: Promise<AppConfig> | null = null;
let appConfigSaveQueue: Promise<AppConfig> = Promise.resolve(null as unknown as AppConfig);

function mergeAppConfig(current: AppConfig, patch: Partial<AppConfig>): AppConfig {
  return {
    ...current,
    ...patch,
    app_settings:
      patch.app_settings && typeof patch.app_settings === "object"
        ? {
            ...(current.app_settings && typeof current.app_settings === "object" ? current.app_settings : {}),
            ...patch.app_settings,
          }
        : patch.app_settings ?? current.app_settings,
    viewer_settings:
      patch.viewer_settings && typeof patch.viewer_settings === "object"
        ? {
            ...(current.viewer_settings && typeof current.viewer_settings === "object" ? current.viewer_settings : {}),
            ...patch.viewer_settings,
          }
        : patch.viewer_settings ?? current.viewer_settings,
    production_defaults: patch.production_defaults
      ? { ...current.production_defaults, ...patch.production_defaults }
      : current.production_defaults,
    player: patch.player ? { ...current.player, ...patch.player } : current.player,
  };
}

async function fetchAppConfigWithRetry(): Promise<AppConfig> {
  // The window can appear before the backend is listening; retry short-lived
  // network-level failures instead of surfacing a startup race as an error.
  const maxAttempts = 30;
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await fetchJson<AppConfig>("/app-config", undefined, t("api.couldNotLoadAppSettings"));
    } catch (error) {
      const isNetworkError = error instanceof TypeError;
      if (!isNetworkError || attempt >= maxAttempts) {
        throw error;
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
}

export async function getAppConfig() {
  if (appConfigLoadPromise) {
    return appConfigLoadPromise;
  }
  const saveRevision = appConfigSaveRevision;
  appConfigLoadPromise = fetchAppConfigWithRetry()
    .then((config) => {
      // A GET started before a completed PUT may contain an older snapshot.
      if (saveRevision === appConfigSaveRevision) cachedAppConfig = config;
      return cachedAppConfig ?? config;
    })
    .finally(() => {
      appConfigLoadPromise = null;
    });
  return appConfigLoadPromise;
}

export async function patchAppConfig(patch: Partial<AppConfig>) {
  appConfigSaveQueue = appConfigSaveQueue
    .catch(() => cachedAppConfig as AppConfig)
    .then(async () => {
      const current = cachedAppConfig ?? await getAppConfig();
      const next = mergeAppConfig(current, patch);
      cachedAppConfig = await fetchJson<AppConfig>(
        "/app-config",
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(next),
        },
        t("api.couldNotSaveAppSettings"),
      );
      appConfigSaveRevision += 1;
      return cachedAppConfig;
    });
  return appConfigSaveQueue;
}

export type ViewerBookmark = {
  id: string;
  segment_uid: string;
  resolved_location?: {
    stale: boolean;
    reason?: string | null;
    path?: string | null;
    segment_no?: number | null;
    segment_uid?: string | null;
    block_index?: number | null;
  } | null;
  text: string;
  note?: string;
  chapter_title?: string | null;
  chapter_percent?: number | null;
  document_percent?: number | null;
  created_at: string;
};

/** A bookmark keeps the time inside the sentence, like Readio's. */
export type ViewerBookmarkPayload = {
  segment_uid: string;
  text: string;
  offset_ms: number;
};

/** Same categories as Readio's scraps. */
export type ScrapCategory = "UNKNOWN" | "AUDIO_ISSUE";
export const scrapCategoryLabels: Record<ScrapCategory, string> = { get UNKNOWN() { return t("api.unfamiliarSentence"); }, get AUDIO_ISSUE() { return t("api.audioIssue"); } };
export type ViewerScrap = ViewerBookmark & { category: ScrapCategory; note: string };

export async function getViewerBookmarks(bookId: string) {
  return fetchJson<{ book_id: string; items: ViewerBookmark[] }>(
    `/books/${encodeURIComponent(bookId)}/bookmarks`,
    undefined,
    t("bookmarks.couldNotLoadBookmarks"),
  );
}

export async function addViewerBookmark(bookId: string, payload: ViewerBookmarkPayload) {
  return fetchJson<{ book_id: string; item: ViewerBookmark; items: ViewerBookmark[] }>(
    `/books/${encodeURIComponent(bookId)}/bookmarks`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    t("api.couldNotAddBookmark"),
  );
}

export async function deleteViewerBookmark(bookId: string, bookmarkId: string) {
  return fetchJson<{ book_id: string; items: ViewerBookmark[] }>(
    `/books/${encodeURIComponent(bookId)}/bookmarks/${encodeURIComponent(bookmarkId)}`,
    { method: "DELETE" },
    t("api.couldNotRemoveBookmark"),
  );
}

export async function getViewerScraps(bookId: string) {
  return fetchJson<{ book_id: string; items: ViewerScrap[] }>(
    `/books/${encodeURIComponent(bookId)}/scraps`, undefined, t("api.couldNotLoadClips"));
}

/** Scraps a sentence, or updates its category and note when it is already scrapped. */
export async function saveViewerScrap(bookId: string, payload: { segment_uid: string; text: string; category: ScrapCategory; note?: string }) {
  return fetchJson<{ book_id: string; item: ViewerScrap; items: ViewerScrap[] }>(
    `/books/${encodeURIComponent(bookId)}/scraps`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) },
    t("api.couldNotClipSentence"),
  );
}

export async function updateViewerScrap(bookId: string, scrapId: string, category: ScrapCategory, note: string) {
  return fetchJson<{ book_id: string; items: ViewerScrap[] }>(
    `/books/${encodeURIComponent(bookId)}/scraps/${encodeURIComponent(scrapId)}`,
    { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ category, note }) },
    t("api.couldNotEditClip"),
  );
}

export async function deleteViewerScrap(bookId: string, scrapId: string) {
  return fetchJson<{ book_id: string; items: ViewerScrap[] }>(
    `/books/${encodeURIComponent(bookId)}/scraps/${encodeURIComponent(scrapId)}`,
    { method: "DELETE" }, t("api.couldNotRemoveClip"));
}
