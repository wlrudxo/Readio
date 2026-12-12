import "./assets/tailwind.css";
import "./assets/style.css";

import { createPinia } from "pinia";
import { createApp } from "vue";
import App from "./App.vue";
import { router } from "./router";
import { useUiStore } from "./store/uiStore";

const pinia = createPinia();
// Apply the stored theme before the first paint.
useUiStore(pinia);
createApp(App).use(pinia).use(router).mount("#app");
