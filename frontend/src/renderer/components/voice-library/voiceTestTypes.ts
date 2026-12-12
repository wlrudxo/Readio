import type { VoiceSourceClip } from "../../store/voiceTestStore";

export type VoiceSourceSet = {
  id: string;
  label: string;
  source_path: string;
  created_at?: string | null;
  skipped_count?: number | null;
  imported_count?: number | null;
  filtered_count?: number | null;
  filtered_duration_sec?: number | null;
  clip_count?: number;
  clips: VoiceSourceClip[];
};

export type PhraseItem = {
  id: string;
  text: string;
  note: string;
  enabled: boolean;
};

export type PhraseConfig = {
  schema_version: number;
  items: PhraseItem[];
};

export type LibraryVoice = {
  id: string;
  voice_key: string;
  display_name: string;
  work: string;
  gender: "female" | "male" | "other" | "unknown";
  tags: string[];
  enabled: boolean;
  ready: boolean;
  clip_count: number;
  effective_duration_sec: number;
};

export type LibraryVoiceClip = {
  clip_uid: string;
  enabled: boolean;
  file_exists: boolean;
};
