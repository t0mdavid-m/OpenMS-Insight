<template>
  <v-btn
    v-if="store.enabled"
    variant="text"
    icon
    size="small"
    :title="title"
    :aria-label="title"
    :aria-pressed="store.panelOpen"
    @click="store.panelOpen = !store.panelOpen"
  >
    <v-icon>{{ store.items.length ? 'mdi-comment-text-outline' : 'mdi-comment-plus-outline' }}</v-icon>
  </v-btn>
</template>

<script lang="ts">
import { defineComponent } from 'vue'
import { useAnnotationStore } from '@/stores/annotations'

/**
 * Opens the notes on the view, for views without the plot toolbar (a table, a
 * sequence): beside their full screen switch, where the engine keeps
 * annotations for the view.
 */
export default defineComponent({
  name: 'AnnotationButton',
  setup() {
    return { store: useAnnotationStore() }
  },
  computed: {
    title(): string {
      const count = this.store.items.length
      return count ? `Notes on this view (${count})` : 'Add a note on this view'
    },
  },
})
</script>
