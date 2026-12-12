import { defineStore } from "pinia";
import { ref } from "vue";

export type ConfirmTone = "default" | "danger" | "warning";

export type ConfirmRequest = {
  title: string;
  message?: string;
  details?: string[];
  confirmText?: string;
  cancelText?: string;
  tone?: ConfirmTone;
};

type ActiveConfirm = ConfirmRequest & {
  id: string;
};

export const useConfirmStore = defineStore("confirm", () => {
  const activeConfirm = ref<ActiveConfirm | null>(null);
  let resolver: ((value: boolean) => void) | null = null;

  function closeCurrent(result: boolean) {
    if (resolver) {
      resolver(result);
      resolver = null;
    }
    activeConfirm.value = null;
  }

  function openConfirm(request: ConfirmRequest) {
    if (resolver) {
      resolver(false);
      resolver = null;
    }

    activeConfirm.value = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      ...request,
    };

    return new Promise<boolean>((resolve) => {
      resolver = resolve;
    });
  }

  function confirm() {
    closeCurrent(true);
  }

  function cancel() {
    closeCurrent(false);
  }

  return {
    activeConfirm,
    openConfirm,
    confirm,
    cancel,
  };
});
