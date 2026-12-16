<template>
  <nav class="tools" aria-label="Workspace Tools">
    <div class="tool-group" role="group" aria-label="History">
      <button type="button" class="tool-button" title="Undo (Ctrl+Z)" :disabled="undoDisabled" @click="emit('undo')">
        <el-icon aria-hidden="true"><RefreshLeft /></el-icon>
        <span>Undo</span>
      </button>
      <button type="button" class="tool-button" title="Redo (Ctrl+Y)" :disabled="redoDisabled" @click="emit('redo')">
        <el-icon aria-hidden="true"><RefreshRight /></el-icon>
        <span>Redo</span>
      </button>
    </div>

    <span class="tool-divider" aria-hidden="true" />

    <div class="tool-group" role="group" aria-label="Precision and Geometry">
      <button type="button" class="tool-button" :title="snapEnabled ? 'Disable snapping' : 'Enable snapping'"
        :aria-pressed="snapEnabled" @click="emit('snap', !snapEnabled)">
        <el-icon aria-hidden="true"><Magnet /></el-icon>
        <span>Snap</span>
      </button>
      <button type="button" class="tool-button" title="Measure horizontal distance" :aria-pressed="measureActive"
        :disabled="measureDisabled" @click="emit('measure')">
        <el-icon aria-hidden="true"><Odometer /></el-icon>
        <span>Measure</span>
      </button>
      <button type="button" class="tool-button" :title="smoothDisabled ? 'Select a boundary to smooth' : 'Smooth selected boundary'"
        :disabled="smoothDisabled" @click="emit('smooth')">
        <el-icon aria-hidden="true"><MagicStick /></el-icon>
        <span>Smooth</span>
      </button>
      <button type="button" class="tool-button"
        :title="connectivityActive ? 'Clear connectivity check' : 'Check road connectivity (Green = connected, Red = disconnected)'"
        :aria-pressed="connectivityActive" :disabled="connectivityDisabled" @click="emit('connectivity')">
        <el-icon aria-hidden="true"><Share /></el-icon>
        <span>Connectivity</span>
      </button>
      <WorkspaceToolMenu :open="openTool === 'centerlines'" @update:open="setOpen('centerlines', $event)"
        label="Centerlines">
        <template #icon><Guide /></template>
        <template #default="{ close }">
          <el-button type="primary" size="small" :disabled="centerlinesDisabled" @click="close(); emit('generateCenterlines')">
            Generate All Centerlines
          </el-button>
        </template>
      </WorkspaceToolMenu>
    </div>

    <span class="tool-divider" aria-hidden="true" />

    <div class="tool-group" role="group" aria-label="Point Cloud">
      <WorkspaceToolMenu :open="openTool === 'attributes'" @update:open="setOpen('attributes', $event)"
        label="Attributes" :width="255">
        <template #icon><Histogram /></template>
        <slot name="attributes" />
      </WorkspaceToolMenu>
      <WorkspaceToolMenu :open="openTool === 'filters'" @update:open="setOpen('filters', $event)"
        label="Filter" :width="285">
        <template #icon><Filter /></template>
        <slot name="filters" />
      </WorkspaceToolMenu>
    </div>

    <span class="tool-divider" aria-hidden="true" />

    <div class="tool-group" role="group" aria-label="Reference Layers">
      <WorkspaceToolMenu :open="openTool === 'tiles'" @update:open="setOpen('tiles', $event)" label="Tiles" :width="240">
        <template #icon><Grid /></template>
        <label v-for="source in grids" :key="source.id" class="tool-check" :title="source.state === 'ready' ? undefined : 'Not configured'">
          <input type="checkbox" :checked="visibility[source.id]" :disabled="source.state !== 'ready'"
            @change="emit('layer', source.id, checked($event))">{{ referenceLabel(source) }}
          <small v-if="source.state !== 'ready'">Not configured</small>
        </label>
        <label v-if="grid" class="tool-check">
          Tile zoom
          <input type="number" min="0" max="24" step="1" :disabled="!grid.adjustableZoom"
            :value="gridZoom ?? grid.zoom" @change="setGridZoom">
        </label>
        <small v-if="grid && !grid.adjustableZoom">The project sets this grid’s zoom level.</small>
        <label class="tool-check"><input type="checkbox" :checked="meshIds" :disabled="!grid"
          @change="emit('meshIds', checked($event))">Show mesh IDs</label>
      </WorkspaceToolMenu>
      <WorkspaceToolMenu :open="openTool === 'basemap'" @update:open="setOpen('basemap', $event)" label="Basemap" :width="250">
        <template #icon><MapLocation /></template>
        <label v-for="source in basemaps" :key="source.id" class="tool-check" :title="source.state === 'ready' ? undefined : 'Not configured'">
          <input type="checkbox" :checked="visibility[source.id]" :disabled="source.state !== 'ready'"
            @change="emit('layer', source.id, checked($event))">{{ referenceLabel(source) }}
          <small v-if="source.state !== 'ready'">Not configured</small>
        </label>
        <label class="tool-check"><input type="checkbox" :checked="annotationOnTop"
          @change="emit('annotationOnTop')">Annotations on top</label>
      </WorkspaceToolMenu>
    </div>
  </nav>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { Filter, Grid, Guide, Histogram, MagicStick, Magnet, MapLocation, Odometer, RefreshLeft, RefreshRight, Share } from '@element-plus/icons-vue'
import type { ReferenceLayer } from '../utils/referenceLayerScene'
import WorkspaceToolMenu from './WorkspaceToolMenu.vue'

const props = defineProps<{
  snapEnabled: boolean; undoDisabled: boolean; redoDisabled?: boolean; smoothDisabled: boolean
  connectivityActive?: boolean; connectivityDisabled?: boolean
  layers: ReferenceLayer[]; visibility: Record<string, boolean>; gridZoom: number | null
  meshIds: boolean; annotationOnTop: boolean
  measureActive: boolean; measureDisabled: boolean; centerlinesDisabled: boolean
}>()
const emit = defineEmits<{
  snap: [enabled: boolean]; undo: []; redo: []; smooth: []; connectivity: []
  layer: [id: string, visible: boolean]; gridZoom: [level: number]; meshIds: [visible: boolean]; annotationOnTop: []
  measure: []; generateCenterlines: []
}>()
const grids = computed(() => props.layers.filter(layer => layer.kind === 'grid'))
const grid = computed(() => grids.value.find(layer => layer.state === 'ready'))
const basemaps = computed(() => props.layers.filter(layer => layer.kind === 'map' || layer.kind === 'satellite'))
const openTool = ref('')

function referenceLabel(source: ReferenceLayer) {
  switch (source.kind) {
    case 'grid': return 'Tile grid'
    case 'map': return 'Street map'
    case 'satellite': return 'Satellite imagery'
    default: return 'Reference layer'
  }
}

function setOpen(tool: string, open: boolean) {
  if (open) openTool.value = tool
  else if (openTool.value === tool) openTool.value = ''
}

function checked(event: Event) {
  return (event.target as HTMLInputElement).checked
}
function setGridZoom(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.validity.valid && Number.isInteger(input.valueAsNumber)) emit('gridZoom', input.valueAsNumber)
  else input.value = String(props.gridZoom ?? grid.value?.zoom ?? '')
}
</script>

<style scoped>
.tools {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  min-height: 42px;
  overflow-x: auto;
  scrollbar-width: thin;
  background: var(--workspace-surface, #f7f9fc);
  border-bottom: 1px solid var(--workspace-border);
}
.tools > * { flex-shrink: 0; }
.tool-group {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.tool-divider {
  width: 1px;
  height: 20px;
  background: var(--workspace-border);
  margin: 0 2px;
}
.tool-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: var(--workspace-tool-size);
  padding: 0 10px;
  border: 1px solid var(--workspace-border);
  border-radius: var(--workspace-radius, 6px);
  color: inherit;
  background: var(--workspace-panel);
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.tool-button .el-icon { font-size: var(--workspace-icon-size); }
.tool-button:hover:enabled, .tool-button[aria-pressed='true'] {
  color: var(--workspace-accent);
  background: var(--workspace-active);
  border-color: var(--workspace-accent);
}
.tool-button:focus-visible { outline: 2px solid var(--workspace-accent); outline-offset: -2px; }
.tool-button:disabled { color: var(--el-text-color-disabled); background: var(--el-fill-color-lighter); cursor: default; }
.tool-check { display: flex; align-items: center; gap: 7px; font-size: 12px; }
.tool-check small { margin-left: auto; }
.tool-check input[type="checkbox"] { accent-color: var(--el-color-primary); }
.tool-check input[type="number"] { width: 64px; margin-left: auto; color: inherit; background: var(--el-fill-color); border: 1px solid var(--el-border-color); padding: 4px; }
small { color: var(--el-text-color-secondary); }
</style>
