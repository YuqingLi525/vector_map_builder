<template>
  <div v-if="open" class="smoothing-panel">
      <label>Smoothing Strength <output>{{ Math.round(strength * 100) }}%</output>
        <input v-model.number="strength" type="range" min="0.05" max="1" step="0.05" :disabled="busy">
      </label>
      <label>Max Offset (m)
        <input v-model.number="maxOffset" type="number" min="0.001" step="0.05" :disabled="busy">
      </label>
      <p v-if="preview" aria-live="polite">
        Max offset {{ preview.max_displacement.toFixed(3) }} m, {{ preview.anchor_indices.length }} fixed anchors
      </p>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="actions">
        <el-button size="small" :disabled="busy || !valid" @click="buildPreview">Preview</el-button>
        <el-button size="small" type="primary" :disabled="busy || !preview" @click="apply">Apply Smooth</el-button>
        <el-button size="small" link :disabled="busy" @click="close">Cancel</el-button>
      </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, watch, type Ref } from 'vue'
import {
  commitBoundarySmoothing, getLinestring, previewBoundarySmoothing, restoreBoundaryGeometry,
  type BoundaryGeometryEdit, type BoundarySmoothing,
} from '../api'
import type { DrawingManager } from '../utils/DrawingManager'

const props = defineProps<{ id: number }>()
const emit = defineEmits<{ applied: [result: BoundaryGeometryEdit] }>()
const manager = inject<Ref<DrawingManager | null>>('drawingManager', ref(null))
const open = ref(false)
const busy = ref(false)
defineExpose({ busy, show: () => { open.value = true } })
const strength = ref(0.5)
const maxOffset = ref(0.5)
const valid = computed(() => Number.isFinite(maxOffset.value) && maxOffset.value > 0)
const error = ref('')
const preview = ref<BoundarySmoothing | null>(null)
let mounted = true

function resetPreview() {
  preview.value = null
  manager.value?.showBoundaryPreview()
}

function close() {
  resetPreview()
  error.value = ''
  open.value = false
}

watch([strength, maxOffset], resetPreview)
onBeforeUnmount(() => { mounted = false; resetPreview() })

async function buildPreview() {
  if (!valid.value || busy.value) return
  resetPreview()
  error.value = ''
  busy.value = true
  try {
    const result = await previewBoundarySmoothing(props.id, strength.value, maxOffset.value)
    if (!mounted) return
    preview.value = result
    manager.value?.showBoundaryPreview(result.original, result.candidate)
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Preview failed'
  } finally {
    busy.value = false
  }
}

async function apply() {
  const editing = preview.value
  const editor = manager.value
  if (!editing || !editor || busy.value) return
  const tolerance = maxOffset.value
  busy.value = true
  error.value = ''
  try {
    const result = await commitBoundarySmoothing(editing.id, editing.revision, strength.value, tolerance)
    close()
    emit('applied', result)
    const restore = async (expected: number[], geometry: number[]) => {
      const current = await getLinestring(editing.id)
      if (current.revision === undefined || current.coords.length !== expected.length
        || expected.some((coordinate, index) => coordinate !== current.coords[index])) {
        throw new Error('Boundary was modified elsewhere. Please re-select and preview again.')
      }
      emit('applied', await restoreBoundaryGeometry(editing.id, current.revision, geometry, tolerance))
    }
    editor.pushHistory({
      type: 'smooth_boundary', description: 'Smooth Boundary',
      undo: () => restore(result.coords, editing.original),
      redo: () => restore(editing.original, result.coords),
    })
  } catch (failure) {
    resetPreview()
    error.value = failure instanceof Error ? failure.message : 'Failed to apply smoothing'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.smoothing-panel { display: grid; gap: 8px; margin-bottom: 12px; font-size: 12px; justify-items: start; }
label { display: grid; grid-template-columns: 1fr auto; align-items: center; width: 100%; gap: 6px; }
input[type="range"] { grid-column: 1 / -1; accent-color: var(--el-color-primary); }
input[type="number"] { max-width: 72px; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter); border: 1px solid var(--el-border-color); }
p { margin: 0; color: var(--workspace-muted); }
[role="alert"] { color: var(--el-color-danger); }
.actions { display: flex; flex-wrap: wrap; gap: 6px; }
.actions .el-button { margin: 0; }
</style>
