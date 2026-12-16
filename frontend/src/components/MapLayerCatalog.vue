<template>
  <details ref="catalog" class="map-layers">
    <summary>Layer Manager</summary>
    <div v-for="group in groups" :key="group.id" class="layer-group">
      <div class="heading">
        <strong>{{ group.name }}</strong>
        <el-button link size="small" @click="toggleGroup(group.id)">{{ enabled(group.id) ? 'Hide Group' : 'Show Group' }}</el-button>
      </div>
      <div v-for="layer in layers.filter(item => item.group === group.id)" :key="layer.id" class="layer">
        <input type="checkbox" :id="`layer-${layer.id}`" :checked="layer.visible" :disabled="layer.state === 'unavailable'"
          :aria-label="`Show ${layer.name}`" @change="emit('toggle', layer.id, ($event.target as HTMLInputElement).checked)">
        <button v-if="layer.editable" type="button" :aria-pressed="layer.active" @click="emit('activate', layer.id)">{{ layer.name }}</button>
        <label v-else :for="`layer-${layer.id}`">{{ layer.name }}</label>
        <small v-if="layer.detail">{{ layer.detail }}</small>
        <small v-else-if="layer.state === 'empty'">Empty</small>
      </div>
    </div>
  </details>
</template>

<script lang="ts">
export interface WorkspaceLayer {
  id: string
  name: string
  group: 'elements' | 'base' | 'reference'
  visible: boolean
  state: 'ready' | 'empty' | 'unavailable'
  detail?: string
  editable?: boolean
  active?: boolean
}
</script>

<script setup lang="ts">
import { ref } from 'vue'

const catalog = ref<HTMLDetailsElement>()
defineExpose({ show: () => {
  if (!catalog.value) return
  catalog.value.open = true
  catalog.value.scrollIntoView({ block: 'nearest' })
} })

const props = defineProps<{ layers: WorkspaceLayer[] }>()
const emit = defineEmits<{ toggle: [id: string, visible: boolean]; activate: [id: string] }>()
const groups = [
  { id: 'elements', name: 'Element Layers' },
  { id: 'base', name: 'Base Layers' },
  { id: 'reference', name: 'Reference Layers' },
] as const

function enabled(group: WorkspaceLayer['group']) {
  return props.layers.some(layer => layer.group === group && layer.visible)
}

function toggleGroup(group: WorkspaceLayer['group']) {
  const value = !enabled(group)
  for (const layer of props.layers) {
    if (layer.group === group && layer.state !== 'unavailable') emit('toggle', layer.id, value)
  }
}
</script>

<style scoped>
.map-layers { padding: 6px 8px; border: 1px solid var(--workspace-border); border-radius: 4px; font-size: 12px; }
summary { color: var(--workspace-accent); cursor: pointer; }
.heading { display: flex; justify-content: space-between; align-items: center; padding-top: 4px; }
.heading strong { font-size: 11px; color: var(--workspace-muted); }
.layer { display: grid; grid-template-columns: 16px minmax(0, 1fr); align-items: center; gap: 0 6px; padding: 3px 0; }
.layer input { accent-color: var(--el-color-primary); }
.layer button { border: none; background: transparent; color: inherit; text-align: left; cursor: pointer; }
.layer button[aria-pressed=true] { color: var(--workspace-accent); }
.layer small { grid-column: 2; overflow-wrap: anywhere; color: var(--workspace-muted); }
</style>
