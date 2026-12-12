import { defineStore } from "pinia";
import { ref } from "vue";

export type ToastType = "info" | "success" | "warning" | "error";

export type ToastItem = {
  id: string;
  type: ToastType;
  message: string;
  durationMs: number;
};

const DEFAULT_DURATION_MS = 2600;
const MAX_TOAST_COUNT = 4;

export const useToastStore = defineStore("toast", () => {
  const items = ref<ToastItem[]>([]);
  const dismissTimers = new Map<string, number>();

  function dismissToast(id: string) {
    const timerId = dismissTimers.get(id);
    if (timerId !== undefined) {
      window.clearTimeout(timerId);
    }
    dismissTimers.delete(id);
    items.value = items.value.filter((item) => item.id !== id);
  }

  function pushToast(input: {
    type?: ToastType;
    message: string;
    durationMs?: number;
  }) {
    const toast: ToastItem = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      type: input.type ?? "info",
      message: input.message,
      durationMs: Math.max(600, input.durationMs ?? DEFAULT_DURATION_MS),
    };

    items.value = [...items.value, toast].slice(-MAX_TOAST_COUNT);

    const timerId = window.setTimeout(() => {
      dismissToast(toast.id);
    }, toast.durationMs);
    dismissTimers.set(toast.id, timerId);

    return toast.id;
  }

  return {
    items,
    pushToast,
    dismissToast,
  };
});
