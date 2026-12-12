import { defineStore } from "pinia";
import { ref } from "vue";

// Voice test run shapes are shared between the test tab and this store. The store
// holds the latest generated reference-set run so it survives navigating away and
// back; it is in-memory only, so it naturally clears on app restart.

export type VoiceSourceClip = {
  id: string;
  label: string;
  folder: string;
  filename: string;
  relative_path: string;
  source_path: string;
  original_path: string;
  extension: string;
  duration_sec?: number | null;
};

export type VoiceTestResult = {
  text_index: number;
  text: string;
  audio_path: string;
  seed_base?: number;
  generated_at?: string;
  duration_sec?: number | null;
};

export type VoiceTestRunResult = {
  id: string;
  source_set_id: string;
  created_at: string;
  completed_at?: string;
  texts: string[];
  selected_clips: VoiceSourceClip[];
  raw_reference_seconds: number;
  effective_reference_seconds: number;
  max_ref_seconds: number;
  phrase_notes?: string[];
  results: VoiceTestResult[];
};

export const useVoiceTestStore = defineStore("voiceTest", () => {
  const voiceTestRun = ref<VoiceTestRunResult | null>(null);

  function clear() {
    voiceTestRun.value = null;
  }

  return { voiceTestRun, clear };
});
