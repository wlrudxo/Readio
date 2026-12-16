export type TtsSegmentViewItem = {
  segment_no: number;
  segment_uid?: string | null;
  path?: string | null;
  block_index?: number | null;
  sentence_index?: number | null;
  text_start?: number | null;
  text_end?: number | null;
  content_kind?: string | null;
  text: string;
  tts_text?: string | null;
  text_kind?: string | null;
  speaker?: string | null;
  speaker_key?: string | null;
  speaker_name?: string | null;
  ref_audio?: string | null;
  generated_speaker_key?: string | null;
  generated_speaker_name?: string | null;
  generated_ref_audio?: string | null;
  generated_voice?: {
    asset_revision?: number | null;
    asset_fingerprint?: string | null;
    effective_reference_seconds?: number | null;
    clip_count?: number | null;
  } | null;
  current_speaker_key?: string | null;
  current_speaker_name?: string | null;
  current_ref_audio?: string | null;
  current_voice_asset?: {
    voice_key?: string | null;
    asset_revision?: number | null;
    asset_fingerprint?: string | null;
    clip_count?: number | null;
    raw_reference_seconds?: number | null;
  } | null;
  skip_tts?: boolean;
  pause_ms?: number | null;
  generated?: boolean;
  has_segment_audio?: boolean;
  duration_ms?: number | null;
  audio_segment_path?: string | null;
  last_generated_at?: string | null;
  stale?: boolean;
  needs_regen?: boolean;
  generatable?: boolean;
  generation_block_reason?: string | null;
  status_category?: "unlabeled" | "labeled" | "generated" | "needs_regen" | "missing_audio" | "skipped" | string;
  status_label?: string | null;
  status_tone?: "neutral" | "info" | "success" | "warning" | "danger" | string | null;
  change_reasons?: {
    character_changed?: boolean;
    voice_changed?: boolean;
    voice_asset_changed?: boolean;
    tts_changed?: boolean;
    generation_settings_changed?: boolean;
  };
  metadata?: Record<string, unknown>;
};

export type VoiceReferenceOption = {
  id: string;
  label: string;
  path: string;
  clip_count?: number;
  effective_duration_sec?: number;
  target_duration_sec?: number;
  readiness?: string;
};

export type AudiobookCharacter = {
  uiId: string;
  speakerKey: string;
  name: string;
  voicePath: string;
};

export type CharacterCastPayload = {
  book_title?: string | null;
  items?: Array<{
    speaker_key: string;
    name?: string | null;
    ref_audio?: string | null;
  }>;
};

export type TtsRuleScope = "global" | "project";
export type TtsRuleMode = "literal" | "regex" | "skip";

export type TtsRuleItem = {
  uiId: string;
  id?: string | null;
  scope: TtsRuleScope;
  mode: TtsRuleMode;
  pattern: string;
  replace: string;
  pauseMs: number | null;
  enabled: boolean;
};

export type TtsRulesPayload = {
  mode?: string;
  scopes?: {
    global_path?: string;
    project_path?: string;
  };
  items?: Array<{
    id?: string | null;
    scope?: string;
    mode?: string;
    pattern?: string;
    replace?: string | null;
    pause_ms?: number | null;
    enabled?: boolean;
  }>;
};

export type TtsRulesPreviewPayload = {
  text?: string | null;
  tts_text?: string | null;
  skip_tts?: boolean;
  pause_ms?: number | null;
};

export type TtsJobManifestSummary = {
  job_id?: string;
  status?: string;
  selected_count?: number;
  skip_count?: number;
  completed_segment_nos?: number[];
  final_segment_nos?: number[];
  published_segments?: string[];
  run_dir_removed?: boolean;
  error?: {
    ui?: import("../../i18n").UiMessage;
    detail?: { ui?: import("../../i18n").UiMessage };
    type?: string;
    message?: string;
  } | null;
  updated_at?: string;
};
