import { t } from "../i18n";
import catalog from "../../../../shared/tts_models.json";
import type { TtsAppSettings } from "../store/appSettingsStore";

export const ttsModels = catalog;

export function getTtsModel(checkpoint: string) {
  const model = ttsModels.find((item) => item.checkpoint === checkpoint);
  if (!model) throw new Error(t("ttsModels.unknownTTSModel", checkpoint));
  return model;
}

export function selectTtsModel(settings: TtsAppSettings, checkpoint: string): TtsAppSettings {
  const model = getTtsModel(checkpoint);
  const modelSteps = { ...settings.modelSteps, [settings.checkpoint]: settings.numSteps };
  return { ...settings, checkpoint, numSteps: modelSteps[checkpoint] ?? model.defaultSteps, modelSteps };
}
