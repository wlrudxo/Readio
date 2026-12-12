import { useTooltipStore } from "../store/tooltipStore";

export function useHoverTooltip() {
  const tooltipStore = useTooltipStore();

  function showTooltip(event: MouseEvent | FocusEvent, text: string) {
    const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect();
    tooltipStore.showTooltip({
      text,
      x: event instanceof MouseEvent ? event.clientX : bounds.left + bounds.width / 2,
      y: event instanceof MouseEvent ? event.clientY : bounds.top,
    });
  }

  function hideTooltip() {
    tooltipStore.hideTooltip();
  }

  return {
    hideTooltip,
    showTooltip,
  };
}
