import { createRouter, createWebHashHistory } from "vue-router";
import AppLayout from "./components/layout/AppLayout.vue";
import LibraryPage from "./pages/LibraryPage.vue";

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    {
      path: "/",
      component: AppLayout,
      redirect: "/library",
      children: [
        {
          path: "/library",
          name: "library",
          component: LibraryPage,
        },
        {
          path: "/voice-library",
          name: "voice-library",
          component: () => import("./pages/VoiceLibraryPage.vue"),
        },
        {
          path: "/settings",
          name: "settings",
          component: () => import("./pages/SettingsPage.vue"),
        },
      ],
    },
    {
      path: "/viewer/:bookId?",
      name: "viewer",
      component: () => import("./pages/ViewerPage.vue"),
    },
    {
      path: "/compact-player",
      name: "compact-player",
      component: () => import("./pages/CompactPlayerWindowPage.vue"),
    },
  ],
});
