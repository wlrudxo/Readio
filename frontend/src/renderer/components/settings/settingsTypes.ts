export type ReferenceVoiceItem = {
  id: string;
  label: string;
  path: string;
  clip_count?: number;
  effective_duration_sec?: number;
  target_duration_sec?: number;
  readiness?: string;
};

export type TtsSampleResult = {
  audio_path: string;
  tts_text: string;
  seed_base: number;
  num_steps: number;
  generated_at: string;
};

export type MaintenanceResult = {
  status?: string;
  book_count?: number;
  affected_book_count?: number;
  updated_count?: number;
  skipped_count?: number;
  orphan_count?: number;
  deleted_count?: number;
  size_bytes?: number;
  errors?: Array<{ book_id?: string; error?: string; detail?: string }>;
};

export type DataDirPayload = {
  data_dir: string;
  configured_data_dir: string;
  local_config_path: string;
  projects_dir?: string;
  source_dir?: string;
  user_data_dir?: string;
  restart_required?: boolean;
};
