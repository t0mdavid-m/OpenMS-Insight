<template>
  <div class="label-format">
    <div v-for="(field, i) in ordered" :key="field.id" class="field-row">
      <label class="check">
        <input type="checkbox" :checked="shown.has(field.id)" @change="toggle(field.id)" />
        {{ field.name }}
      </label>
      <button
        v-if="shown.has(field.id) && i > 0"
        class="move"
        :title="`Show ${field.name.toLowerCase()} earlier`"
        @click="moveUp(field.id)"
      >
        ↑
      </button>
    </div>
    <div class="inline">
      <label>
        Decimals
        <input
          type="number"
          min="0"
          max="6"
          :value="format.decimals"
          @input="$emit('change', { decimals: Number(($event.target as HTMLInputElement).value) })"
        />
      </label>
      <label>
        Between
        <select
          :value="format.separator"
          @change="$emit('change', { separator: ($event.target as HTMLSelectElement).value })"
        >
          <option value="newline">New line</option>
          <option value=" ">Space</option>
          <option value=" · ">·</option>
          <option value=", ">Comma</option>
        </select>
      </label>
    </div>
    <label class="check">
      <input
        type="checkbox"
        :checked="format.units"
        @change="$emit('change', { units: ($event.target as HTMLInputElement).checked })"
      />
      Units (Da, m/z)
    </label>
  </div>
</template>

<script lang="ts">
import { defineComponent, type PropType } from 'vue'
import { LABEL_FIELDS, type LabelField, type LabelFormat } from '@/utils/annotationModel'

/** The content of a peak label: which values it shows, in which order and how. */
export default defineComponent({
  name: 'LabelFormatFields',
  props: {
    format: { type: Object as PropType<LabelFormat>, required: true },
  },
  emits: ['change'],
  computed: {
    shown(): Set<LabelField> {
      return new Set(this.format.fields)
    },
    /** The shown fields in their order, then the others */
    ordered(): { id: LabelField; name: string }[] {
      const byId = new Map(LABEL_FIELDS.map((field) => [field.id, field]))
      const first = this.format.fields.map((id) => byId.get(id)!).filter(Boolean)
      return [...first, ...LABEL_FIELDS.filter((field) => !this.shown.has(field.id))]
    },
  },
  methods: {
    toggle(id: LabelField) {
      const fields = this.shown.has(id) ? this.format.fields.filter((f) => f !== id) : [...this.format.fields, id]
      this.$emit('change', { fields })
    },
    moveUp(id: LabelField) {
      const fields = [...this.format.fields]
      const i = fields.indexOf(id)
      if (i > 0) [fields[i - 1], fields[i]] = [fields[i], fields[i - 1]]
      this.$emit('change', { fields })
    },
  },
})
</script>

<style scoped>
.field-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.check {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 3px 0;
  cursor: pointer;
}
.move {
  font: inherit;
  color: inherit;
  background: transparent;
  border: 1px solid rgba(128, 128, 128, 0.3);
  border-radius: 4px;
  padding: 0 6px;
  cursor: pointer;
}
.inline {
  display: flex;
  gap: 10px;
  margin: 6px 0;
}
.inline label {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.inline input {
  width: 56px;
}
input,
select {
  font: inherit;
  color: inherit;
  background: transparent;
  border: 1px solid rgba(128, 128, 128, 0.3);
  border-radius: 4px;
  padding: 2px 4px;
}
select option {
  color: #262730;
}
</style>
