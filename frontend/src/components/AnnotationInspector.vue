<template>
  <section v-if="selected" class="annotation-detail" aria-live="polite">
    <div class="selection-heading">
      <strong>{{ detail?.label ?? 'Selected Feature' }} #{{ selected.id }}</strong>
      <div class="selection-actions">
        <slot name="actions" />
        <el-button size="small" link @click="$emit('clear')">Clear</el-button>
      </div>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!detail" class="inspector-muted">Loading details…</p>
    <template v-else>
      <dl class="fields">
        <template v-for="(value, field) in detail.attrs" :key="field">
          <dt>{{ field }}</dt><dd>{{ value }}</dd>
        </template>
        <template v-for="link in detail.relations" :key="link.label">
          <dt>{{ link.label }}</dt><dd>{{ link.ids.map(id => `#${id}`).join(', ') || '—' }}</dd>
        </template>
      </dl>
      <details v-for="path in detail.paths" :key="path.label">
        <summary>{{ path.label }} ({{ path.coords.length / 3 }} pts)</summary>
        <ol class="coordinates">
          <li v-for="i in Math.floor(path.coords.length / 3)" :key="i">
            <button type="button" class="coordinate"
              :aria-pressed="editingVertices ? pointId !== undefined && path.pointIds?.[i - 1] === pointId : activePoint === path.label + i"
              @click="focusPoint(path, i, $event.shiftKey)">{{ coordinateAt(path.coords, i - 1) }}</button>
          </li>
        </ol>
      </details>
    </template>
  </section>
  <p v-else class="empty-selection">Select a feature on the canvas or from a list</p>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import type { MapPosition } from '../api'
import type { AnnotationSelection } from '../utils/DrawingManager'
import type { AnnotationDetail } from '../utils/annotationDetail'

defineProps<{
  selected: AnnotationSelection | null
  detail: AnnotationDetail | null
  error: string
  editingVertices?: boolean
  pointId?: number
}>()
const emit = defineEmits<{ clear: []; focusPoint: [position: MapPosition, lineId?: number, pointId?: number, multi?: boolean] }>()
const activePoint = ref('')

function focusPoint(path: AnnotationDetail['paths'][number], index: number, multi: boolean) {
  const i = (index - 1) * 3
  activePoint.value = path.label + index
  emit('focusPoint', [path.coords[i], path.coords[i + 1], path.coords[i + 2]], path.lineId, path.pointIds?.[index - 1], multi)
}

function coordinateAt(coords: number[], index: number): string {
  return coords.slice(index * 3, index * 3 + 3).map(value => value.toFixed(2)).join(', ')
}
</script>

<style scoped>
.annotation-detail, .empty-selection { margin-bottom: 12px; font-size: 12px; }
.empty-selection, .inspector-muted, dt { color: var(--workspace-muted); }
.selection-heading { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding-bottom: 8px; }
.selection-actions { display: flex; align-items: center; gap: 5px; }
.fields { display: grid; grid-template-columns: minmax(52px, max-content) minmax(0, 1fr); gap: 4px 10px; margin-bottom: 8px; }
dd { overflow-wrap: anywhere; }
summary { cursor: pointer; padding-block: 3px; }
.coordinates { padding-left: 22px; max-height: 12rem; overflow: auto; font-variant-numeric: tabular-nums; }
.coordinate { padding: 2px 5px; border: 1px solid transparent; border-radius: 3px; background: transparent; color: inherit; font: inherit; cursor: pointer; }
.coordinate:hover, .coordinate[aria-pressed='true'] { border-color: var(--workspace-accent); color: var(--workspace-accent); }
</style>
