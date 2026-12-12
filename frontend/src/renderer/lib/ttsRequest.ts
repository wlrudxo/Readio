import type { TtsAppSettings } from "../store/appSettingsStore";

type TtsSynthesisRequestOverrides = {
  seedBase?: number;
  numSteps?: number;
};

export function buildTtsSynthesisRequestSettings(
  tts: TtsAppSettings,
  overrides: TtsSynthesisRequestOverrides = {},
) {
  return {
    checkpoint: tts.checkpoint,
    num_steps: overrides.numSteps ?? tts.numSteps,
    precision_mode: tts.precisionMode,
    seed_base: overrides.seedBase ?? tts.seedBase,
    max_ref_seconds: tts.maxRefSeconds,
    ref_normalize_db: tts.refNormalizeDb,
    cfg_guidance_mode: tts.cfgGuidanceMode,
    cfg_scale_speaker: tts.cfgScaleSpeaker,
    truncation_factor: tts.truncationFactor,
    rescale_k: tts.rescaleK,
    rescale_sigma: tts.rescaleSigma,
  };
}

export function buildTtsProjectGenerationRequestSettings(
  tts: TtsAppSettings,
  overrides: TtsSynthesisRequestOverrides = {},
) {
  return {
    ...buildTtsSynthesisRequestSettings(tts, overrides),
    irodori_worker_count: tts.irodoriWorkerCount,
    same_speaker_pause_ms: tts.sameSpeakerPauseMs,
    paragraph_break_pause_ms: tts.paragraphBreakPauseMs,
    speaker_change_pause_ms: tts.speakerChangePauseMs,
  };
}

export function buildTtsGenerationPlanSettings(
  tts: TtsAppSettings,
  overrides: TtsSynthesisRequestOverrides = {},
) {
  return buildTtsSynthesisRequestSettings(tts, overrides);
}

export function buildTtsGenerationStatusQuery(
  tts: TtsAppSettings,
  overrides: TtsSynthesisRequestOverrides = {},
) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(buildTtsGenerationPlanSettings(tts, overrides))) {
    if (value === null || value === undefined) continue;
    params.set(key, String(value));
  }
  return params.toString();
}
