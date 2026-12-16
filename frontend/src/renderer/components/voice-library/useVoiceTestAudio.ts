import { t } from "../../i18n";
import { onBeforeUnmount, ref } from "vue";
import { useToastStore } from "../../store/toastStore";

export function useVoiceTestAudio() {
  const toastStore = useToastStore();
  const activeAudio = ref<HTMLAudioElement | null>(null);
  const playingAudioKey = ref("");

  function stopActiveAudio() {
    activeAudio.value?.pause();
    activeAudio.value = null;
    playingAudioKey.value = "";
  }

  function toggleAudio(key: string, url: string) {
    if (!url) return;
    if (playingAudioKey.value === key) { stopActiveAudio(); return; }
    stopActiveAudio();
    const audio = new Audio(url);
    activeAudio.value = audio;
    playingAudioKey.value = key;
    audio.addEventListener("ended", stopActiveAudio, { once: true });
    audio.addEventListener("error", stopActiveAudio, { once: true });
    void audio.play().catch(() => {
      stopActiveAudio();
      toastStore.pushToast({ type: "error", message: t("voiceTestAudio.audioPlaybackFailed"), durationMs: 2600 });
    });
  }


  onBeforeUnmount(stopActiveAudio);
  return { playingAudioKey, stopActiveAudio, toggleAudio };
}
