<script setup lang="ts">
import { t } from "../../i18n";
import { computed } from "vue";
import { Plus, Trash2 } from "lucide-vue-next";
import ViewerPanelSection from "./ViewerPanelSection.vue";
import type { AudiobookCharacter, VoiceReferenceOption } from "./ViewerWorkspaceProduction.types";

const props = defineProps<{
  collapsed: boolean;
  ready: boolean;
  loading: boolean;
  saving: boolean;
  message: string;
  characters: AudiobookCharacter[];
  speakerLabelCounts: Record<string, number>;
  voiceReferenceOptions: VoiceReferenceOption[];
}>();

const emit = defineEmits<{
  retry: [];
  toggle: [];
  add: [];
  remove: [characterUiId: string];
  "persist-key": [characterUiId: string, event: Event];
  "update-name": [characterUiId: string, event: Event];
  "persist-name": [characterUiId: string, event: Event];
  "update-voice": [characterUiId: string, event: Event];
}>();

const summary = computed(() => {
  const missing = props.characters.filter(character => !character.voicePath).length;
  return t("characterCastSection.peopleCount", props.characters.length) + (missing ? t("characterCastSection.unassigned", missing) : "");
});

const fieldClass = "rounded-md border border-transparent bg-transparent px-2 py-1 outline-none transition-colors hover:border-border/70 focus:border-primary focus:bg-card";
</script>

<template>
  <ViewerPanelSection :title="t('characterCastSection.cast')" :summary="summary" :collapsed="collapsed" @toggle="emit('toggle')">
    <template #actions>
      <span v-if="saving || message" class="mr-1 text-[11px] text-faint-foreground">{{ saving ? t("libraryBookNotes.saving") : message }}</span>
      <button
        type="button"
        class="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        v-if="ready"
        :title="t('characterCastSection.addCharacter')"
        @click="emit('add')"
      >
        <Plus :size="15" />
      </button>
    </template>

    <p v-if="loading" class="text-sm text-faint-foreground">{{ t("libraryBookNotes.loading") }}</p>
    <button v-else-if="!ready" type="button" class="text-sm text-primary" @click="emit('retry')">{{ t("batchGenerateSection.reload") }}</button>
    <ul class="-mx-2 divide-y divide-border/50">
      <li v-for="character in characters" :key="character.uiId" class="space-y-0.5 py-1.5">
        <div class="flex items-center gap-1">
          <input
            :class="fieldClass"
            class="min-w-0 flex-1 text-sm font-medium text-foreground"
            type="text"
            :aria-label="t('characterCastSection.name')"
            :value="character.name"
            @input="emit('update-name', character.uiId, $event)"
            @blur="emit('persist-name', character.uiId, $event)"
          >
          <span class="shrink-0 text-[11px] tabular-nums text-faint-foreground" :title="t('characterCastSection.segmentLabels')">{{ speakerLabelCounts[character.speakerKey] ?? 0 }}</span>
          <button
            v-if="character.speakerKey !== 'narrator'"
            type="button"
            class="flex size-7 shrink-0 items-center justify-center rounded-md text-faint-foreground transition-colors hover:bg-destructive-soft hover:text-destructive"
            :title="t('characterCastSection.deleteCharacter')"
            @click="emit('remove', character.uiId)"
          >
            <Trash2 :size="14" />
          </button>
          <span v-else class="size-7 shrink-0" />
        </div>
        <div class="flex items-center gap-1 pr-8">
          <input
            :class="fieldClass"
            class="w-2/5 min-w-0 font-mono text-[11px] text-muted-foreground"
            type="text"
            :aria-label="t('app.speakerKey')"
            :value="character.speakerKey"
            @blur="emit('persist-key', character.uiId, $event)"
          >
          <select
            class="min-w-0 flex-1 rounded-md border border-border/60 bg-card px-1.5 py-1 text-xs outline-none focus:border-primary"
            :class="character.voicePath ? 'text-soft-foreground' : 'text-warning'"
            :aria-label="t('settingsTtsPanel.voice')"
            :value="character.voicePath"
            @change="emit('update-voice', character.uiId, $event)"
          >
            <option value="">{{ t("characterCastSection.chooseVoice") }}</option>
            <option v-for="voice in voiceReferenceOptions" :key="voice.id" :value="voice.path">{{ voice.label }}</option>
          </select>
        </div>
      </li>
    </ul>
  </ViewerPanelSection>
</template>
