<template>
  <form class="line-properties" aria-label="LineString Properties" @submit.prevent="save">
    <fieldset :disabled="busy">
      <legend>LineString Properties</legend>
      <div class="property-values">
        <label>Type
          <select v-model="type" @change="setType">
            <option v-if="!TYPE_LABELS[detail.attrs.type]" :value="detail.attrs.type" disabled>{{ detail.attrs.type }}</option>
            <option v-for="(label, key) in TYPE_LABELS" :key="key" :value="key">{{ typeLabels[key] ?? label }}</option>
          </select>
        </label>
        <label>Subtype
          <select v-model="subtype" :disabled="!subtypes.length">
            <option v-if="!subtypes.length" value="">None</option>
            <option v-for="option in subtypes" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
        </label>
      </div>
      <div v-if="type !== 'stop_line'" class="property-roles" role="group" aria-label="Boundary Roles">
        <label><input v-model="roles" type="checkbox" value="road">Road Boundary</label>
        <label><input v-model="roles" type="checkbox" value="lane">Lane Boundary</label>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <el-button size="small" type="primary" native-type="submit" :disabled="!modified || !TYPE_LABELS[type]" :loading="busy">
        Save Properties
      </el-button>
    </fieldset>
  </form>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { BoundaryRole, LineProperties } from '../api'
import type { AnnotationDetail } from '../utils/annotationDetail'
import { LINESTRING_SUBTYPE_OPTIONS, TYPE_LABELS } from '../utils/DrawingManager'

const props = defineProps<{ detail: AnnotationDetail; busy: boolean; error: string }>()
const emit = defineEmits<{ save: [properties: LineProperties] }>()
const typeLabels: Record<string, string> = { line_thin: 'Lane Line (Thin)', line_thick: 'Lane Line (Thick)' }
const originalRoles = computed<BoundaryRole[]>(() => {
  const { attrs, relations } = props.detail
  if (attrs.type === 'stop_line') return []
  if (attrs.boundary_roles !== undefined) {
    return attrs.boundary_roles.split(',').filter((role): role is BoundaryRole => role === 'road' || role === 'lane').sort()
  }
  const roles: BoundaryRole[] = []
  if (attrs.type === 'road_border') roles.push('road')
  if (relations[0]?.ids.length) roles.push('lane')
  return roles.sort()
})
const type = ref('')
const subtype = ref('')
const roles = ref<BoundaryRole[]>([])

watch(() => props.detail, detail => {
  type.value = detail.attrs.type ?? ''
  subtype.value = detail.attrs.subtype ?? ''
  roles.value = [...originalRoles.value]
}, { immediate: true })

const subtypes = computed(() => {
  const items = LINESTRING_SUBTYPE_OPTIONS[type.value] ?? []
  const previous = props.detail.attrs.subtype ?? ''
  if (type.value === props.detail.attrs.type && !items.some(item => item.value === previous) &&
      (previous || items.length)) {
    return [{ value: previous, label: previous || 'Unset' }, ...items]
  }
  return items
})

const modified = computed(() =>
  type.value !== props.detail.attrs.type || subtype.value !== (props.detail.attrs.subtype ?? '') ||
  [...roles.value].sort().join(',') !== originalRoles.value.join(','))

function setType() {
  subtype.value = LINESTRING_SUBTYPE_OPTIONS[type.value]?.[0]?.value ?? ''
  roles.value = type.value === 'road_border' ? ['road']
    : type.value === 'line_thin' || type.value === 'line_thick' ? ['lane'] : []
}

function save() {
  if (!props.busy && modified.value) emit('save', { type: type.value, subtype: subtype.value, roles: [...roles.value] })
}
</script>

<style scoped>
.line-properties { margin-block: 10px; }
fieldset { border: 1px solid var(--workspace-border); border-radius: 5px; padding: 8px; display: grid; gap: 8px; font-size: 12px; }
legend { padding: 0 4px; }
.property-values { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
.property-values label { display: grid; gap: 4px; }
select { width: 100%; padding: 4px; border: 1px solid var(--workspace-border); border-radius: 4px; color: inherit; }
.property-roles { display: flex; flex-wrap: wrap; gap: 10px; }
.property-roles label { display: flex; align-items: center; gap: 4px; }
input { accent-color: var(--workspace-accent); }
[role='alert'] { color: #a6312d; }
.el-button { justify-self: start; }
</style>
