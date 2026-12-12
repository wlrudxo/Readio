import { completionSoundOptions, type CompletionSoundId } from "../store/appSettingsStore";
import { localAudioUrl } from "./electronBridge";

export function playCompletionSound(soundId: CompletionSoundId) {
  const option = completionSoundOptions.find((item) => item.id === soundId) ?? completionSoundOptions[0];
  const audio = new Audio(localAudioUrl(option.path));
  audio.volume = 0.85;
  void audio.play().catch((error) => {
    console.warn("Completion sound playback failed", error);
  });
}
