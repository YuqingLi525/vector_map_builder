<template>
  <section class="lanelet-selection-action" aria-label="Create Lanelet">
    <p v-if="reason" role="status">{{ reason }}</p>
    <el-button v-else-if="!open" type="primary" size="small" @click="start">Create Lanelet</el-button>
    <template v-else>
      <div class="candidate-bounds">
        <span>Left #{{ left }}</span><span>Right #{{ right }}</span>
        <el-button link size="small" :disabled="committing" @click="swap">Swap Sides</el-button>
      </div>
      <div class="candidate-fields">
        <label>Direction
          <select v-model="direction" :disabled="committing">
            <option value="forward">Forward</option>
            <option value="backward">Backward</option>
          </select>
        </label>
        <label>Lane Subtype
          <select v-model="subtype" :disabled="committing">
            <option v-for="(label, value) in LANELET_SUBTYPE_LABELS" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="loading" role="status">Validating boundaries…</p>
      <div class="candidate-actions">
        <el-button v-if="!candidate && !loading" size="small" :disabled="committing" @click="load">Retry Preview</el-button>
        <el-button type="primary" size="small" :loading="committing" :disabled="!candidate || blocked"
          @click="commit">Create Lanelet</el-button>
        <el-button link size="small" :disabled="committing" @click="close">Cancel</el-button>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { inject, onBeforeUnmount, ref, shallowRef, watch, type Ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { createLanelet, previewLanelet, type LaneletGeometry, type LaneletPreview } from '../api'
import { LANELET_SUBTYPE_LABELS, type DrawingManager } from '../utils/DrawingManager'

const props = defineProps<{ ids: [number, number]; reason: string; blocked: boolean }>()
const emit = defineEmits<{ created: [lane: LaneletGeometry] }>()
const manager = inject<Ref<DrawingManager | null>>('drawingManager', ref(null))
const open = ref(false)
const left = ref(props.ids[0])
const right = ref(props.ids[1])
const direction = ref<'forward' | 'backward'>('forward')
const subtype = ref('road')
const candidate = shallowRef<LaneletPreview | null>(null)
const loading = ref(false)
const committing = ref(false)
const error = ref('')
let revision = 0

defineExpose({ committing })

function render() {
  manager.value?.showLaneletPreview(candidate.value?.left_coords, candidate.value?.right_coords, direction.value)
}

watch(direction, render)
watch(() => props.reason, reason => { if (reason) close() })

function close() {
  revision++
  open.value = false
  loading.value = false
  candidate.value = null
  render()
}

function start() {
  left.value = props.ids[0]
  right.value = props.ids[1]
  direction.value = 'forward'
  subtype.value = 'road'
  open.value = true
  void load()
}

async function load() {
  const request = ++revision
  loading.value = true
  candidate.value = null
  error.value = ''
  render()
  try {
    const preview = await previewLanelet(left.value, right.value)
    if (request === revision) {
      candidate.value = preview
      render()
    }
  } catch (failure) {
    if (request === revision) error.value = failure instanceof Error ? failure.message : 'Boundary preview failed'
  } finally {
    if (request === revision) loading.value = false
  }
}

function swap() {
  const previousLeft = left.value
  left.value = right.value
  right.value = previousLeft
  void load()
}

async function commit() {
  const preview = candidate.value
  if (!preview || committing.value || props.blocked) return
  committing.value = true
  error.value = ''
  try {
    const overlaps = manager.value?.checkLaneletOverlap(preview.left_coords, preview.right_coords) ?? []
    if (overlaps.length > 0) {
      try {
        await ElMessageBox.confirm(`New lanelet overlaps with ${overlaps.map(id => `#${id}`).join(', ')}. Continue anyway?`,
          'Lanelet Overlap', { type: 'warning', confirmButtonText: 'Create Anyway', cancelButtonText: 'Cancel' })
      } catch {
        return
      }
    }
    if (candidate.value !== preview) return
    const attrs = { subtype: subtype.value, direction: direction.value }
    const { id } = await createLanelet(preview.left_id, preview.right_id, attrs, preview.revision)
    const { revision: _revision, ...geometry } = preview
    close()
    emit('created', { ...geometry, id, attrs })
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '创建车道失败'
    candidate.value = null
    render()
  } finally {
    committing.value = false
  }
}

onBeforeUnmount(close)
</script>

<style scoped>
.lanelet-selection-action { display: grid; gap: 8px; }
.candidate-bounds, .candidate-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.candidate-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.candidate-fields label { display: grid; gap: 3px; }
select { min-width: 0; padding: 4px; border: 1px solid var(--workspace-border); border-radius: 4px; }
[role='alert'] { color: var(--el-color-danger); }
</style>
