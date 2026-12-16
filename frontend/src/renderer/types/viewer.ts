export type ViewerChapter = {
  source?: string;
  chapter_uid?: string;
  index: number;
  path: string;
  href?: string;
  navigation?: ReaderNavigationTarget | null;
  range?: ReaderSegmentRange;
  label_range?: ReaderSegmentRange;
  title: string;
  preview: string;
  char_count: number;
};

export type ViewerBook = {
  id: string;
  book_id?: string;
  source_kind: "project" | "package";
  can_produce: boolean;
  package_version?: number;
  title: string;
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
    extent?: number | string | null;
    character_count?: number | null;
    external_ids?: Record<string, string> | null;
    metadata_source?: {
      provider?: string | null;
      confidence?: string | null;
      score?: number | null;
      auto_applied?: boolean | null;
      checked_at?: string | null;
    } | null;
    metadata_lookup?: {
      selected?: {
        title?: string | null;
      } | null;
      rejected_count?: number | null;
      candidate_count?: number | null;
      errors?: string[] | null;
    } | null;
    cover_image?: string | null;
  };
  library?: {
    character_count?: number | null;
    chapter_count?: number | null;
    extract_progress_percent?: number | null;
  };
};

export type ViewerPayload = {
  book: ViewerBook;
  chapters: ViewerChapter[];
  spine_paths?: string[];
  spine_roles?: Record<string, string>;
  initial_navigation?: ReaderNavigationTarget | null;
  spine_boundaries?: Record<string, ReaderSpineBoundary>;
  document_segment_range?: ReaderDocumentSegmentRange;
};

export type ReaderDocumentSection = {
  spine_index: number;
  path: string;
  role?: string | null;
  title: string;
  chapter_index?: number | null;
  chapter_path: string;
  chapter_title: string;
  asset_base_path: string;
  char_count: number;
  html: string;
  text_preview: string;
};

export type ReaderDocumentPayload = ViewerPayload & {
  _cache_version?: number;
  _source_mtimes?: Record<string, number | null>;
  position_scheme: "spine-block-segment-v2-reader-model";
  segment_uid_index?: Record<string, ReaderSegmentUidIndexItem>;
  segment_no_index?: Record<string, ReaderSegmentNoIndexItem>;
  sections: ReaderDocumentSection[];
};

export type ReaderNavigationTarget = {
  kind: "path" | "segment";
  path: string;
  segment_no?: number | null;
  segment_uid?: string | null;
  block_index?: number | null;
};

export type ReaderSegmentUidIndexItem = {
  segmentNo: number;
  path: string;
  blockIndex: number;
};

export type ReaderSegmentNoIndexItem = ReaderSegmentUidIndexItem & {
  segmentUid?: string | null;
};

export type ReaderSegmentRange = {
  start_segment_no?: number | null;
  end_segment_no?: number | null;
  start_text_segment_no?: number | null;
  end_text_segment_no?: number | null;
};

export type ReaderSpineBoundary = {
  firstSegmentNo: number | null;
  lastSegmentNo: number | null;
  firstAnchorSegmentNo: number | null;
  lastAnchorSegmentNo: number | null;
  firstTextSegmentNo: number | null;
  lastTextSegmentNo: number | null;
  hasSegments: boolean;
  hasAnchors: boolean;
  hasTextSegments: boolean;
  hasTextAnchors: boolean;
};

export type ReaderDocumentSegmentRange = {
  start_segment_no?: number | null;
  end_segment_no?: number | null;
  start_text_segment_no?: number | null;
  end_text_segment_no?: number | null;
};
