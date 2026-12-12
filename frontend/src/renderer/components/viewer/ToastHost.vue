<script setup lang="ts">
import { storeToRefs } from "pinia";
import { X } from "lucide-vue-next";
import { useToastStore } from "../../store/toastStore";

const toastStore = useToastStore();
const { items } = storeToRefs(toastStore);
</script>

<template>
  <div class="pointer-events-none fixed left-1/2 top-4 z-[200] flex w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 flex-col gap-2">
    <transition-group
      enter-active-class="transition duration-180 ease-out"
      enter-from-class="translate-y-1 opacity-0"
      enter-to-class="translate-y-0 opacity-100"
      leave-active-class="transition duration-150 ease-in"
      leave-from-class="translate-y-0 opacity-100"
      leave-to-class="translate-y-1 opacity-0"
    >
      <div
        v-for="item in items"
        :key="item.id"
        class="pointer-events-auto rounded-2xl border px-4 py-3 shadow-lg backdrop-blur"
        :class="{
          'border-info/30 bg-info-soft text-info': item.type === 'info',
          'border-success/30 bg-success-soft text-success': item.type === 'success',
          'border-warning/30 bg-warning-soft text-warning': item.type === 'warning',
          'border-destructive/30 bg-destructive-soft text-destructive': item.type === 'error',
        }"
      >
        <div class="flex items-start gap-3">
          <p class="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm font-medium">
            {{ item.message }}
          </p>
          <button
            type="button"
            class="rounded-full p-1 text-current/60 transition hover:bg-black/5 hover:text-current"
            @click="toastStore.dismissToast(item.id)"
          >
            <X class="h-4 w-4" />
          </button>
        </div>
      </div>
    </transition-group>
  </div>
</template>
