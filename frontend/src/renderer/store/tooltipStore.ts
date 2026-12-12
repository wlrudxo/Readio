import { defineStore } from "pinia";

type TooltipState = {
  visible: boolean;
  text: string;
  x: number;
  y: number;
};

export const useTooltipStore = defineStore("tooltip", {
  state: (): TooltipState => ({
    visible: false,
    text: "",
    x: 0,
    y: 0,
  }),
  actions: {
    showTooltip(input: { text: string; x: number; y: number }) {
      this.visible = true;
      this.text = input.text;
      this.x = input.x;
      this.y = input.y;
    },
    hideTooltip() {
      this.visible = false;
      this.text = "";
    },
  },
});
