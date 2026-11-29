<template>
  <div v-if="linked.length" class="linked-views">
    <v-menu location="top start" :close-on-content-click="false">
      <template #activator="{ props: menu }">
        <v-btn
          v-bind="menu"
          size="small"
          variant="tonal"
          prepend-icon="mdi-dock-right"
          :title="'Show the views linked to this one beside it'"
        >
          Linked views
          <v-badge v-if="shown.length" :content="shown.length" inline color="primary" />
        </v-btn>
      </template>
      <v-card min-width="260" density="compact">
        <v-card-subtitle class="pt-2">Show beside this view</v-card-subtitle>
        <v-list density="compact">
          <v-list-item v-for="frame in linked" :key="frame.id" @click="toggle(frame.id)">
            <template #prepend>
              <v-checkbox-btn :model-value="shown.includes(frame.id)" density="compact" />
            </template>
            <v-list-item-title>{{ frame.title }}</v-list-item-title>
            <v-list-item-subtitle>Shares {{ frame.shared.join(', ') }}</v-list-item-subtitle>
          </v-list-item>
        </v-list>
        <v-card-actions>
          <v-btn size="small" @click="showAll">Show all</v-btn>
          <v-btn size="small" :disabled="!shown.length" @click="hideAll">Hide all</v-btn>
        </v-card-actions>
      </v-card>
    </v-menu>
  </div>
</template>

<script lang="ts">
import { defineComponent, type PropType } from 'vue'
import { framesVersion, linkedFrames, setSidebar, sidebarIds } from '@/utils/stage'

/**
 * In full screen, lists the views of the page linked to this one (sharing a
 * selection identifier) and shows the ticked ones in a sidebar beside it.
 * They stay the page's own views, so selections keep flowing both ways.
 */
export default defineComponent({
  name: 'LinkedViewsMenu',
  props: {
    identifiers: { type: Array as PropType<string[]>, required: true },
  },
  setup() {
    return { framesVersion, sidebarIds }
  },
  computed: {
    linked(): { id: string; title: string; shared: string[] }[] {
      void this.framesVersion
      const own = new Set(this.identifiers)
      return linkedFrames(this.identifiers).map((frame) => ({
        id: frame.id,
        title: frame.title,
        shared: frame.identifiers.filter((identifier) => own.has(identifier)),
      }))
    },
    shown(): string[] {
      const ids = new Set(this.linked.map((frame) => frame.id))
      return this.sidebarIds.filter((id) => ids.has(id))
    },
  },
  methods: {
    toggle(id: string) {
      const next = this.shown.includes(id) ? this.shown.filter((x) => x !== id) : [...this.shown, id]
      // Keep the page's order (nearest first), whatever the order of the clicks
      setSidebar(this.linked.map((frame) => frame.id).filter((x) => next.includes(x)))
    },
    showAll() {
      setSidebar(this.linked.map((frame) => frame.id))
    },
    hideAll() {
      setSidebar([])
    },
  },
})
</script>

<style scoped>
.linked-views {
  position: fixed;
  left: 12px;
  bottom: 12px;
  z-index: 20;
}
</style>
