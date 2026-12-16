<template>
  <el-dialog v-model="stopLineOpen" append-to-body title="Generate Stop Line from Lanelet" width="min(420px, 94vw)">
    <p>Linked Lanelet #{{ stopLineLaneletId }}</p>
        <div class="form-row">
          <label>Offset (m)</label>
          <el-input-number
            v-model="stopLineOffset"
            :min="-50"
            :max="50"
            :step="1"
            size="small"
            controls-position="right"
          />
        </div>
        <div class="form-row">
          <label>Width (m)</label>
          <el-input-number
            v-model="stopLineWidth"
            :min="0.5"
            :max="20"
            :step="0.5"
            size="small"
            placeholder="Blank = lane width"
            controls-position="right"
          />
          <el-button
            size="small"
            link
            @click="stopLineWidth = undefined"
          >
            Reset
          </el-button>
        </div>
        <el-button
          size="small"
          type="primary"
          class="stopline-gen-btn"
          :loading="generatingStopLine"
          :disabled="!stopLineLaneletId || !drawingManager"
          @click="generateStopLineCoords"
        >
          Generate Stop Line
        </el-button>
        <div class="stopline-tip">
          Inspect the position on the canvas, then click "Finish" to save.
        </div>
  </el-dialog>

  <el-dialog v-model="listOpen" append-to-body :title="`LineStrings (${filteredLines.length})`"
    :show-close="!batchApplying && !batchDeleting" :close-on-click-modal="!batchApplying && !batchDeleting"
    :close-on-press-escape="!batchApplying && !batchDeleting" width="min(680px, 94vw)" @closed="exitBatchMode">
      <div class="list-header">
        <div class="list-header-actions">
          <el-button
            v-if="!batchMode && filteredLines.length"
            size="small"
            link
            @click="enterBatchMode"
          >
            Batch Edit
          </el-button>
          <el-button
            v-if="filteredLines.length && !batchMode"
            size="small"
            link
            type="danger"
            @click="batchDelete(filteredLines.map(line => line.id))"
          >
            Clear Layer
          </el-button>
        </div>
      </div>

      <div class="batch-toolbar" v-if="batchMode">
        <div class="batch-info">
          <span class="batch-count">{{ selectedLines.size }} selected</span>
          <el-button size="small" link @click="selectAll">Select All</el-button>
          <el-button size="small" link @click="invertSelection">Invert</el-button>
          <el-button size="small" link @click="clearSelection">Clear</el-button>
        </div>
        <div class="batch-form">
          <el-select
            v-model="batchType"
            size="small"
            placeholder="Batch change type"
            class="batch-select"
            @change="onBatchTypeChange"
          >
            <el-option
              v-for="t in TYPE_OPTIONS"
              :key="t.value"
              :label="t.label"
              :value="t.value"
            />
          </el-select>
          <el-select
            v-model="batchSubtype"
            size="small"
            placeholder="Batch change subtype"
            class="batch-select"
            :disabled="!batchType || batchSubtypeOptions.length === 0"
          >
            <el-option
              v-for="s in batchSubtypeOptions"
              :key="s.value"
              :label="s.label"
              :value="s.value"
            />
          </el-select>
        </div>
        <div class="batch-actions">
          <el-button
            size="small"
            type="primary"
            :disabled="selectedLines.size === 0 || !batchType"
            :loading="batchApplying"
            @click="applyBatchType"
          >
            Apply
          </el-button>
          <el-button
            size="small"
            type="danger"
            :disabled="selectedLines.size === 0"
            :loading="batchDeleting"
            @click="batchDelete()"
          >
            Batch Delete
          </el-button>
          <el-button size="small" @click="exitBatchMode">Exit</el-button>
        </div>
      </div>

      <div class="line-list">
        <div
          v-for="l in filteredLines"
          :key="l.id"
          class="line-item"
          :class="{ selected: batchMode ? selectedLines.has(l.id) : selectedBoundaryId === lineIdMap.get(l.id) }"
          @click="selectLine(l.id)"
        >
          <el-checkbox
            v-if="batchMode"
            :model-value="selectedLines.has(l.id)"
            @update:model-value="(val: boolean) => toggleLineSelection(l.id, val)"
            @click.stop
          />
          <span class="color-swatch" :style="{ background: colorCss(l.type) }" />
          <div class="line-info">
            <div class="line-title">
              #{{ lineIdMap.get(l.id) ?? l.id }}
              <span class="line-type">{{ typeLabel(l.type) }}</span>
              <span v-if="l.subtype" class="line-subtype">/ {{ subtypeLabel(l.type, l.subtype) }}</span>
            </div>
            <div class="line-meta">{{ l.pointCount }} pts</div>
          </div>
          <el-button
            v-if="!batchMode"
            size="small"
            link
            type="danger"
            @click.stop="handleDelete(l)"
          >
            Delete
          </el-button>
        </div>
        <el-empty v-if="!filteredLines.length" description="No linestrings" :image-size="40" />
      </div>

    <el-divider />

    <div class="legend">
      <div class="legend-title">Type Legend</div>
      <div v-for="t in TYPE_OPTIONS" :key="t.value" class="legend-item">
        <span class="color-swatch" :style="{ background: colorCss(t.value) }" />
        <span>{{ t.label }} ({{ t.value }})</span>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import type { AnnotationSelection } from '../utils/DrawingManager'
import { ref, computed, inject, watch, onBeforeUnmount, type Ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  DrawingManager,
  TYPE_COLORS,
  TYPE_LABELS,
  LINESTRING_SUBTYPE_OPTIONS as SUBTYPE_OPTIONS,
  lineSubtypeLabel,
} from '../utils/DrawingManager'
import {
  updateLinestring,
  deleteLinestring,
  generateStopLine as generateStopLineApi,
} from '../api'

// 从 MapView 注入 internalId → backendId 映射,用于统一显示后端 ID
const lineIdMap = inject<Map<number, number>>('lineIdMap', new Map())
const lineLayerIds = inject<Map<number, string[]>>('lineLayerIds', new Map())
const props = defineProps<{ filterLayer?: string }>()
const annotationSelection = inject<Ref<AnnotationSelection | null>>('annotationSelection', ref(null))
const selectedBoundaryId = computed(() => annotationSelection.value?.kind === 'line'
  ? annotationSelection.value.id : null)

/** 线段类型选项 */
const TYPE_OPTIONS = [
  { value: 'line_thin', label: '车道线（细线）' },
  { value: 'line_thick', label: '车道线（粗线）' },
  { value: 'curbstone', label: '路沿' },
  { value: 'virtual', label: '虚拟线' },
  { value: 'road_border', label: '道路边界' },
  { value: 'stop_line', label: '停止线' },
] as const

interface LineEntry {
  id: number
  type: string
  subtype: string
  pointCount: number
}

const emit = defineEmits<{
  (e: 'line-finished', coords: number[], type: string, subtype: string, id: number, laneletId?: number, selectAfterSave?: boolean): void
  (e: 'line-deleted', id: number, persisted?: boolean): void
  (e: 'line-updated', id: number, type: string, subtype: string): void
  (e: 'line-selected', id: number): void
}>()

// 通过 inject 获取 MapView 提供的 DrawingManager(响应式 ref)
const drawingManagerRef = inject<Ref<DrawingManager | null>>('drawingManager', ref(null))
const drawingManager = computed(() => drawingManagerRef.value)

const isDrawingMode = ref(false)
const pointCount = ref(0)
const lines = ref<LineEntry[]>([])
const listOpen = ref(false)
const stopLineOpen = ref(false)
const filteredLines = computed(() => {
  const layer = props.filterLayer
  if (!layer || !['road_boundaries', 'lane_boundaries', 'stop_lines'].includes(layer)) return lines.value
  return lines.value.filter(line => {
    const id = lineIdMap.get(line.id)
    return id !== undefined && lineLayerIds.get(id)?.includes(layer)
  })
})

function restoreLines(entries: LineEntry[]) {
  lines.value = entries
  selectedLines.value = new Set()
}

defineExpose({
  isDrawingMode,
  pointCount,
  restoreLines,
  forgetLine,
  updateEntry,
  startDrawingTool,
  finish: handleFinish,
  cancel: handleCancel,
  showList: () => { listOpen.value = true },
  showStopLine: (id: number) => { stopLineLaneletId.value = id; stopLineOpen.value = true },
  removeById: (id: number) => {
    const line = lines.value.find(entry => lineIdMap.get(entry.id) === id)
    if (line) return handleDelete(line)
  },
})

function forgetLine(id: number): void {
  lines.value = lines.value.filter(line => line.id !== id)
  selectedLines.value.delete(id)
}

function updateEntry(id: number, type: string, subtype: string) {
  const line = lines.value.find(entry => entry.id === id)
  if (line) Object.assign(line, { type, subtype })
}

// ============================================================
//  停止线生成(根据车道方向自动生成垂直停止线坐标)
// ============================================================
const stopLineLaneletId = ref<number | null>(null)
const stopLineOffset = ref(0)
const stopLineWidth = ref<number | undefined>(undefined)
const generatingStopLine = ref(false)
/**
 * 调用后端生成与车道垂直的停止线坐标,
 * 并通过 DrawingManager.setPendingLineCoords 写入当前绘制中的线段。
 */
async function generateStopLineCoords() {
  if (!stopLineLaneletId.value) {
    ElMessage.warning('请先选择关联车道')
    return
  }
  const dm = drawingManager.value
  if (!dm) {
    ElMessage.warning('Potree 未就绪,无法生成停止线')
    return
  }

  generatingStopLine.value = true
  try {
    const coords = await generateStopLineApi(
      stopLineLaneletId.value,
      stopLineOffset.value,
      stopLineWidth.value,
    )
    if (!coords || coords.length < 6) {
      ElMessage.error('生成的停止线坐标无效')
      return
    }
    // 将生成的坐标写入当前绘制中的线段(会自动清除已有锚点)
    stopLineOpen.value = false
    startDrawingTool('polyline', 'stop_line')
    dm.setPendingLineCoords(coords)
    ElMessage.success('已生成停止线，可在画布预览。点击「完成」保存。')
  } catch (e: any) {
    ElMessage.error('生成停止线失败: ' + (e?.message || ''))
  } finally {
    generatingStopLine.value = false
  }
}

// ============================================================
//  批量操作状态
// ============================================================
const batchMode = ref(false)
const selectedLines = ref<Set<number>>(new Set())
const batchType = ref<string>('')
const batchSubtype = ref<string>('')
const batchApplying = ref(false)
const batchDeleting = ref(false)

/** 批量操作时的子类型选项(跟随 batchType 变化) */
const batchSubtypeOptions = computed(() => SUBTYPE_OPTIONS[batchType.value] ?? [])

/** 批量类型变化时,重置批量子类型 */
function onBatchTypeChange(val: string) {
  const opts = SUBTYPE_OPTIONS[val] ?? []
  batchSubtype.value = opts.length ? opts[0].value : ''
}

/** 进入批量操作模式 */
function enterBatchMode() {
  batchMode.value = true
  selectedLines.value = new Set()
  batchType.value = ''
  batchSubtype.value = ''
}

/** 退出批量操作模式 */
function exitBatchMode() {
  batchMode.value = false
  selectedLines.value = new Set()
  batchType.value = ''
  batchSubtype.value = ''
}

/** 切换单条线段的选中状态 */
function toggleLineSelection(id: number, forceVal?: boolean) {
  const newSet = new Set(selectedLines.value)
  const shouldSelect = forceVal !== undefined ? forceVal : !newSet.has(id)
  if (shouldSelect) {
    newSet.add(id)
  } else {
    newSet.delete(id)
  }
  selectedLines.value = newSet
}

function selectLine(id: number) {
  if (batchMode.value) {
    toggleLineSelection(id)
    return
  }
  listOpen.value = false
  emit('line-selected', id)
}

function selectAll() {
  selectedLines.value = new Set(filteredLines.value.map(l => l.id))
}

/** 反选 */
function invertSelection() {
  const newSet = new Set<number>()
  for (const l of filteredLines.value) {
    if (!selectedLines.value.has(l.id)) {
      newSet.add(l.id)
    }
  }
  selectedLines.value = newSet
}

/** 清空选择 */
function clearSelection() {
  selectedLines.value = new Set()
}

/** 批量改类型 */
async function applyBatchType() {
  const ids = Array.from(selectedLines.value)
  if (ids.length === 0) return
  if (!batchType.value) {
    ElMessage.warning('请先选择要应用的类型')
    return
  }

  const type = batchType.value
  const subtype = batchSubtype.value
  const attrs: Record<string, string> = { type, ...(subtype ? { subtype } : {}) }

  batchApplying.value = true
  try {
    const results = await Promise.allSettled(
      ids.map(async (internalId) => {
        const backendId = lineIdMap.get(internalId)
        // 调用后端 API 更新属性(仅改 attrs,不改坐标)
        if (backendId !== undefined) {
          await updateLinestring(backendId, undefined, attrs)
        }
        // 更新 3D 可视化颜色
        drawingManager.value?.updateLineType(internalId, type, subtype)
        // 更新前端列表状态
        const line = lines.value.find(l => l.id === internalId)
        if (line) {
          line.type = type
          line.subtype = subtype
        }
        // 通知 MapView 同步 linestringsForLanelet
        emit('line-updated', internalId, type, subtype)
      }),
    )

    const successCount = results.filter(r => r.status === 'fulfilled').length
    const failCount = results.filter(r => r.status === 'rejected').length
    if (failCount > 0) {
      ElMessage.warning(`已更新 ${successCount} 条,${failCount} 条失败`)
    } else {
      ElMessage.success(`已批量更新 ${successCount} 条线段类型`)
    }
  } catch (e: any) {
    ElMessage.error('批量更新失败: ' + (e?.message ?? '未知错误'))
  } finally {
    batchApplying.value = false
  }
}

/** 批量删除 */
async function batchDelete(ids = Array.from(selectedLines.value)) {
  if (ids.length === 0) return

  try {
    await ElMessageBox.confirm(
      `确定删除选中的 ${ids.length} 条线段?`,
      '批量删除确认',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return // 用户取消
  }

  batchDeleting.value = true
  try {
    const results = await Promise.allSettled(
      ids.map(async (internalId) => {
        const backendId = lineIdMap.get(internalId)
        // 调用后端 API 删除
        if (backendId !== undefined) {
          await deleteLinestring(backendId)
        }
      }),
    )

    const successCount = results.filter(r => r.status === 'fulfilled').length
    const failCount = results.filter(r => r.status === 'rejected').length

    // 更新前端:移除已删除的线段
    for (const [index, internalId] of ids.entries()) {
      if (results[index].status === 'rejected') continue
      drawingManager.value?.removeFinishedLine(internalId)
      const idx = lines.value.findIndex(l => l.id === internalId)
      if (idx >= 0) lines.value.splice(idx, 1)
      // 通知 MapView 同步(lineIdMap 清理 + linestringsForLanelet 移除)
      emit('line-deleted', internalId, true)
    }

    if (failCount > 0) {
      ElMessage.warning(`已删除 ${successCount} 条,${failCount} 条后端删除失败`)
    } else {
      ElMessage.success(`已删除 ${successCount} 条线段`)
    }
    selectedLines.value = new Set()

    // 如果列表已空,自动退出批量模式
    if (lines.value.length === 0) {
      exitBatchMode()
    }
  } catch (e: any) {
    ElMessage.error('批量删除失败: ' + (e?.message ?? '未知错误'))
  } finally {
    batchDeleting.value = false
  }
}

/** 挂载 DrawingManager 回调 */
watch(
  drawingManagerRef,
  (dm) => {
    if (!dm) return
    dm.onPointAdded = (points: number[]) => {
      pointCount.value = Math.floor(points.length / 3)
    }
    dm.onModeChanged = (isDrawing: boolean) => {
      isDrawingMode.value = isDrawing
      if (!isDrawing) pointCount.value = 0
    }
    dm.onLineFinished = (coords: number[], type: string, subtype: string, id: number) => {
      const selectAfterSave = dm.getIsDrawing()
      const laneletId = type === 'stop_line' && selectAfterSave ? stopLineLaneletId.value ?? undefined : undefined
      if (selectAfterSave) dm.stopDrawing()
      lines.value.push({ id, type, subtype, pointCount: Math.floor(coords.length / 3) })
      emit('line-finished', coords, type, subtype, id, laneletId, selectAfterSave)
    }
  },
  { immediate: true },
)

function startDrawingTool(shape: 'polyline' | 'curve', type = 'line_thin') {
  const dm = drawingManager.value
  if (!dm) return
  dm.stopDrawing()
  dm.startDrawing(type, 'solid', shape)
}

function handleFinish() {
  const result = drawingManager.value?.finishLine()
  if (!result) {
    ElMessage.warning('至少需要 2 个不同的点才能完成线段')
  }
}

function handleCancel() {
  drawingManager.value?.stopDrawing()
}

async function handleDelete(l: LineEntry) {
  try {
    await ElMessageBox.confirm(
      `确认删除线段 #${lineIdMap.get(l.id) ?? l.id}?`,
      '删除确认',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return  // 用户取消
  }
  const backendId = lineIdMap.get(l.id)
  if (backendId !== undefined) {
    try {
      await deleteLinestring(backendId)
    } catch (error) {
      ElMessage.error(error instanceof Error ? error.message : '删除线段失败')
      return
    }
  }
  drawingManager.value?.removeFinishedLine(l.id)
  lines.value = lines.value.filter(x => x.id !== l.id)
  emit('line-deleted', l.id, backendId !== undefined)
}

/** 0xRRGGBB -> css 颜色字符串 */
function colorCss(type: string): string {
  const c = TYPE_COLORS[type] ?? 0x999999
  return '#' + c.toString(16).padStart(6, '0')
}

function typeLabel(type: string): string {
  return TYPE_LABELS[type] ?? type
}

function subtypeLabel(type: string, subtype: string): string {
  return lineSubtypeLabel(type, subtype)
}

onBeforeUnmount(() => {
  // 离开面板时退出绘制模式与批量模式,避免事件残留
  drawingManager.value?.stopDrawing()
  exitBatchMode()
})

</script>

<style scoped>

.form-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.form-row label {
  width: 48px;
  font-size: 12px;
  color: var(--el-text-color-regular);
  flex-shrink: 0;
}

.stopline-gen-btn {
  width: 100%;
  margin-top: 4px;
}

.stopline-tip {
  margin-top: 6px;
  font-size: 11px;
  color: var(--el-text-color-secondary);
  line-height: 1.5;
}

.list-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  font-weight: 500;
  color: var(--el-text-color-primary);
  margin-bottom: 8px;
}

.list-header-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.batch-toolbar {
  margin-bottom: 8px;
  padding: 8px;
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 4px;
}

.batch-info {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  font-size: 12px;
}

.batch-count {
  color: var(--el-color-primary);
  font-weight: 500;
  margin-right: 4px;
}

.batch-form {
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}

.batch-select {
  flex: 1;
}

.batch-actions {
  display: flex;
  gap: 6px;
}

.batch-actions .el-button {
  flex: 1;
}

.line-list {
  max-height: 240px;
  overflow-y: auto;
}

.line-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 4px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  cursor: default;
  transition: background 0.15s;
}

.line-item:hover {
  background: var(--el-fill-color-light);
}

.line-item.selected {
  background: var(--el-color-primary-light-9);
  border-left: 3px solid var(--el-color-primary);
  padding-left: 5px;
}

.color-swatch {
  width: 12px;
  height: 12px;
  border-radius: 2px;
  flex-shrink: 0;
  border: 1px solid rgba(0, 0, 0, 0.1);
}

.line-info {
  flex: 1;
  min-width: 0;
}

.line-title {
  font-size: 13px;
  color: var(--el-text-color-primary);
}

.line-type {
  color: var(--el-text-color-regular);
  margin-left: 4px;
}

.line-subtype {
  color: var(--el-text-color-secondary);
}

.line-meta {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 2px;
}

.legend {
  font-size: 12px;
}

.legend-title {
  font-weight: 500;
  color: var(--el-text-color-primary);
  margin-bottom: 6px;
}

.legend-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 3px 0;
  color: var(--el-text-color-regular);
}
</style>
