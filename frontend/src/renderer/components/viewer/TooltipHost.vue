<script setup lang="ts">
import { ref, watch } from "vue";
import { useTooltipStore } from "../../store/tooltipStore";

const tooltipStore = useTooltipStore();
const tooltipElement = ref<HTMLElement | null>(null);
const hostStyle = ref({ left: "0px", top: "0px" });

watch(() => [tooltipStore.visible, tooltipStore.text, tooltipStore.x, tooltipStore.y], () => {
  if (!tooltipElement.value || !tooltipStore.visible) return;
  const { offsetWidth: width, offsetHeight: height } = tooltipElement.value;
  const left = Math.max(8, Math.min(tooltipStore.x - width / 2, window.innerWidth - width - 8));
  const above = tooltipStore.y - height - 10;
  const top = above >= 8 ? above : Math.max(8, Math.min(tooltipStore.y + 16, window.innerHeight - height - 8));
  hostStyle.value = { left: `${left}px`, top: `${top}px` };
}, { flush: "post" });
</script>

<template>
  <Teleport to="body">
    <Transition
      enter-active-class="transition duration-100 ease-out"
      leave-active-class="transition duration-75 ease-in"
      enter-from-class="opacity-0 -translate-y-1"
      leave-to-class="opacity-0 -translate-y-1"
    >
      <div
        v-if="tooltipStore.visible && tooltipStore.text"
        ref="tooltipElement"
        role="tooltip"
        class="pointer-events-none fixed z-[1000] w-max max-w-[min(24rem,calc(100vw-1rem))] whitespace-pre-line break-words rounded-md bg-foreground/92 px-2.5 py-1.5 text-xs font-medium leading-5 text-background shadow-lg backdrop-blur-sm"
        :style="hostStyle"
      >
        {{ tooltipStore.text }}
      </div>
    </Transition>
  </Teleport>
</template>
