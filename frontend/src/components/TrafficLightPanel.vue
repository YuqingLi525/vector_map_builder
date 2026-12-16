<template>
  <div class="traffic-light-panel">
    <template v-if="selectedLight">
      <div class="section-title">Signal State (#{{ selectedLight.id }})</div>
      <div class="state-row">
        <el-button
          v-for="s in ['red', 'yellow', 'green']"
          :key="s"
          size="small"
          :type="state === s ? 'primary' : 'default'"
          @click="handleStateChange(s)"
        >
          {{ stateLabel(s) }}
        </el-button>
      </div>
    </template>

    <details class="panel-fold" :open="!selectedLight">
      <summary>Create Traffic Light</summary>

      <div class="form-row align-top">
        <label>Position</label>
        <div class="pick-box">
          <template v-if="position">
            <span class="pick-coord">
              ({{ position[0].toFixed(2) }}, {{ position[1].toFixed(2) }}, {{ position[2].toFixed(2) }})
            </span>
            <el-button size="small" link type="primary" @click="startPickPosition" :disabled="!drawingManager || isPicking">
              Re-pick
            </el-button>
          </template>
          <template v-else>
            <el-button
              size="small"
              :type="isPicking ? 'warning' : 'primary'"
              :disabled="!drawingManager"
              @click="startPickPosition"
            >
              {{ isPicking ? 'Click on 3D scene...' : 'Pick Position' }}
            </el-button>
          </template>
        </div>
      </div>

      <div class="form-row">
        <label>Lanelet</label>
        <el-select
          v-model="laneletId"
          size="small"
          placeholder="Select lanelet (optional)"
          filterable
          clearable
          :disabled="!lanelets.length"
        >
          <el-option
            v-for="ll in lanelets"
            :key="ll.id"
            :label="`#${ll.id}`"
            :value="ll.id"
          />
        </el-select>
      </div>

      <div class="form-row">
        <label>Heading</label>
        <div class="yaw-control">
          <el-slider
            v-model="yawDeg"
            :min="-180"
            :max="180"
            :step="5"
            style="flex: 1; margin-right: 8px"
            @input="onYawPreview"
          />
          <el-input-number
            v-model="yawDeg"
            size="small"
            :min="-180"
            :max="180"
            :step="5"
            controls-position="right"
            style="width: 90px"
            @input="onYawPreview"
          />
          <span class="unit">°</span>
        </div>
        <el-button
          v-if="laneletId !== null"
          size="small"
          link
          type="primary"
          @click="autoCalcYaw"
        >
          Infer from Lanelet
        </el-button>
      </div>

      <div v-if="previewingYaw" class="hint info" style="font-size: 11px; margin: -4px 0 4px;">
        Preview: {{ yawDeg }}° (drag slider to adjust, click Create to confirm)
      </div>

      <div class="form-row">
        <label>State</label>
        <el-select v-model="state" size="small">
          <el-option label="Red" value="red" />
          <el-option label="Yellow" value="yellow" />
          <el-option label="Green" value="green" />
          <el-option label="Unknown" value="unknown" />
        </el-select>
      </div>

      <el-button
        type="primary"
        size="small"
        class="create-btn"
        :disabled="!canCreate"
        :loading="creating"
        @click="handleCreate"
      >
        Create Traffic Light
      </el-button>

      <div v-if="!drawingManager" class="hint">Potree is not ready; position picking unavailable.</div>
      <div v-else-if="isPicking" class="hint info">Left-click on point cloud to place traffic light · Esc to cancel</div>
    </details>

    <el-divider />

    <details class="panel-fold">
      <summary>Traffic Lights ({{ trafficLights.length }})</summary>
      <div class="list-header">
        <div class="list-actions">
          <el-button size="small" link @click="loadTrafficLights" :loading="loadingList">Refresh</el-button>
          <el-button v-if="trafficLights.length" size="small" link type="danger" @click="handleClearAll">
            Clear All
          </el-button>
        </div>
      </div>

      <div class="light-list">
        <div
          v-for="tl in trafficLights"
          :key="tl.id"
          class="light-item"
          :class="{ active: tl.id === selectedId }"
          @click="selectLight(tl.id)"
        >
          <span class="state-dot" :style="{ background: stateColor(tl.attrs?.state) }" />
          <div class="light-info">
            <div class="light-title">
              #{{ tl.id }}
              <span class="light-state">{{ stateLabel(tl.attrs?.state) }}</span>
            </div>
            <div class="light-meta">
              Pos: ({{ tl.position[0].toFixed(1) }}, {{ tl.position[1].toFixed(1) }}, {{ tl.position[2].toFixed(1) }})
            </div>
            <div class="light-meta" v-if="tl.lanelet_id !== null && tl.lanelet_id !== undefined">
              Lanelet: #{{ tl.lanelet_id }}
            </div>
          </div>
          <el-button size="small" link type="danger" @click.stop="handleDelete(tl)">Delete</el-button>
        </div>
        <el-empty v-if="!trafficLights.length" description="No traffic lights" :image-size="40" />
      </div>
    </details>

    <el-divider />

    <div class="legend">
      <div class="legend-title">State Legend</div>
      <div class="legend-item">
        <span class="state-dot" style="background: #ff0000" />
        <span>Red (red)</span>
      </div>
      <div class="legend-item">
        <span class="state-dot" style="background: #ffaa00" />
        <span>Yellow (yellow)</span>
      </div>
      <div class="legend-item">
        <span class="state-dot" style="background: #00cc00" />
        <span>Green (green)</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { AnnotationSelection } from '../utils/DrawingManager'
import { ref, computed, inject, watch, onBeforeUnmount, type Ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { DrawingManager, TRAFFIC_LIGHT_STATE_COLORS } from '../utils/DrawingManager'
import {
  createTrafficLight,
  listTrafficLights,
  deleteTrafficLight,
  listLanelets,
  type TrafficLight,
} from '../api'

interface LaneletOption {
  id: number
}

const emit = defineEmits<{
  (e: 'traffic-light-created', id: number): void
  (e: 'traffic-light-deleted', id: number): void
  (e: 'traffic-light-selected', id: number): void
  (e: 'traffic-light-state', id: number, state: string): void
}>()

// 通过 inject 获取 MapView 提供的 DrawingManager
const drawingManagerRef = inject<Ref<DrawingManager | null>>('drawingManager', ref(null))
const drawingManager = computed(() => drawingManagerRef.value)

// 创建表单
const position = ref<[number, number, number] | null>(null)
const laneletId = ref<number | null>(null)
const yawDeg = ref(0)
const state = ref<string>('red')
const creating = ref(false)
const isPicking = ref(false)

// 列表
const trafficLights = ref<TrafficLight[]>([])
const lanelets = ref<LaneletOption[]>([])
const loadingList = ref(false)
const selectedId = ref<number | null>(null)
const annotationSelection = inject<Ref<AnnotationSelection | null>>('annotationSelection', ref(null))
watch(annotationSelection, target => {
  selectedId.value = target?.kind === 'traffic-light' ? target.id : null
  if (selectedLight.value) state.value = selectedLight.value.attrs?.state ?? 'red'
})

const canCreate = computed(() => position.value !== null && !isPicking.value)

const selectedLight = computed(() =>
  trafficLights.value.find(t => t.id === selectedId.value) ?? null,
)

// ---------------- 位置拾取 ----------------

/** 启动单点拾取模式 */
function startPickPosition(): void {
  const dm = drawingManager.value
  if (!dm) return
  isPicking.value = true
  dm.onPointPicked = (pos) => {
    position.value = [pos.x, pos.y, pos.z]
    isPicking.value = false
    ElMessage.success('位置已拾取')
  }
  dm.startPicking()
}

/** 取消拾取(组件卸载或切换标签时调用) */
function cancelPick(): void {
  const dm = drawingManager.value
  if (!dm) return
  if (dm.isPickMode()) {
    dm.stopPicking()
  }
  isPicking.value = false
  // 清空回调,避免影响其他组件
  dm.onPointPicked = undefined
  // 清除预览
  clearPreview()
}

// ---------------- 创建 ----------------

async function handleCreate(): Promise<void> {
  if (!position.value) {
    ElMessage.warning('请先拾取红绿灯位置')
    return
  }
  creating.value = true
  try {
    const yawRad = (yawDeg.value * Math.PI) / 180
    const orientation: [number, number, number] = [0, 0, yawRad]
    const res = await createTrafficLight(
      position.value,
      orientation,
      laneletId.value,
      { state: state.value },
    )
    const id: number = res?.id
    if (id === undefined || id === null) {
      ElMessage.warning('创建红绿灯成功,但未返回 id')
      return
    }
    trafficLights.value.push({
      id,
      position: position.value,
      orientation,
      lanelet_id: laneletId.value,
      attrs: { state: state.value },
    })
    drawingManager.value?.addTrafficLightMesh(id, position.value, orientation, state.value)

    ElMessage.success(`红绿灯 #${id} 已创建`)
    emit('traffic-light-created', id)
    selectLight(id)

    // 清除预览
    clearPreview()
    // 重置表单
    position.value = null
    laneletId.value = null
    yawDeg.value = 0
  } catch (e: any) {
    console.error('[TrafficLightPanel] 创建红绿灯失败:', e)
    ElMessage.error('创建红绿灯失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    creating.value = false
  }
}

// ---------------- 加载 ----------------

async function loadTrafficLights(): Promise<void> {
  loadingList.value = true
  try {
    const items = await listTrafficLights()
    // 清空旧可视化
    drawingManager.value?.clearAllTrafficLightMeshes()
    trafficLights.value = items
    for (const tl of items) {
      drawingManager.value?.addTrafficLightMesh(
        tl.id,
        tl.position,
        tl.orientation ?? [0, 0, 0],
        tl.attrs?.state ?? 'red',
      )
    }
    ElMessage.success(`已加载 ${items.length} 个红绿灯`)
  } catch (e) {
    console.warn('[TrafficLightPanel] 加载红绿灯列表失败:', e)
    ElMessage.warning('加载红绿灯列表失败(后端可能未就绪)')
  } finally {
    loadingList.value = false
  }
}

async function loadLanelets(): Promise<void> {
  try {
    const items = await listLanelets()
    lanelets.value = (items as any[]).map(it => ({ id: it.id }))
  } catch {
    // 后端可能未就绪,保持空列表
  }
}

// ---------------- 选择 / 高亮 ----------------

function selectLight(id: number): void {
  // 取消旧高亮
  if (selectedId.value !== null) {
    drawingManager.value?.highlightTrafficLight(selectedId.value, false)
  }
  selectedId.value = id
  drawingManager.value?.highlightTrafficLight(id, true)
  emit('traffic-light-selected', id)
  // 同步状态选择器
  const tl = selectedLight.value
  if (tl) {
    state.value = tl.attrs?.state ?? 'red'
  }
}

function clearSelection(): void {
  if (selectedId.value !== null) {
    drawingManager.value?.highlightTrafficLight(selectedId.value, false)
  }
  selectedId.value = null
}

// ---------------- 删除 ----------------

async function handleDelete(tl: TrafficLight): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除红绿灯 #${tl.id}?此操作不可恢复`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  try {
    await deleteTrafficLight(tl.id)
  } catch (e) {
    console.warn('[TrafficLightPanel] 后端删除红绿灯失败:', e)
    ElMessage.warning('后端删除失败,仅从前端移除')
  }

  drawingManager.value?.removeTrafficLightMesh(tl.id)
  trafficLights.value = trafficLights.value.filter(t => t.id !== tl.id)
  if (selectedId.value === tl.id) {
    clearSelection()
  }
  emit('traffic-light-deleted', tl.id)
  ElMessage.success(`红绿灯 #${tl.id} 已删除`)
}

async function handleClearAll(): Promise<void> {
  try {
    await ElMessageBox.confirm('确认清空所有红绿灯?此操作不可恢复', '清空确认', {
      type: 'warning',
      confirmButtonText: '清空',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }

  const ids = trafficLights.value.map(t => t.id)
  for (const id of ids) {
    try {
      await deleteTrafficLight(id)
    } catch {
      // 忽略单个删除失败
    }
    drawingManager.value?.removeTrafficLightMesh(id)
    emit('traffic-light-deleted', id)
  }
  trafficLights.value = []
  clearSelection()
  ElMessage.success('已清空所有红绿灯')
}

// ---------------- 状态切换 ----------------

async function handleStateChange(newState: string): Promise<void> {
  const tl = selectedLight.value
  if (!tl) return
  // 本地立即更新可视化
  drawingManager.value?.setTrafficLightState(tl.id, newState)
  tl.attrs = { ...tl.attrs, state: newState }
  state.value = newState
  emit('traffic-light-state', tl.id, newState)
  // 后端暂无更新接口,这里仅本地更新(可扩展)
  ElMessage.success(`红绿灯 #${tl.id} 已切换为 ${stateLabel(newState)}`)
}

// ---------------- 工具函数 ----------------

function stateColor(s?: string): string {
  const c = TRAFFIC_LIGHT_STATE_COLORS[s ?? 'unknown'] ?? 0xcccccc
  return '#' + c.toString(16).padStart(6, '0')
}

function stateLabel(s?: string): string {
  switch (s) {
    case 'red': return '红灯'
    case 'yellow': return '黄灯'
    case 'green': return '绿灯'
    default: return '未知'
  }
}

// ---------------- 生命周期 ----------------

let initialized = false
async function initOnce(): Promise<void> {
  if (initialized) return
  if (!drawingManager.value) return
  initialized = true
  await Promise.all([loadTrafficLights(), loadLanelets()])
}

watch(drawingManagerRef, () => {
  initOnce()
}, { immediate: true })

// 当用户选择关联 Lanelet 时,自动推算红绿灯朝向
watch(laneletId, (newId) => {
  if (newId === null) return
  autoCalcYaw()
})

/** 根据车道方向自动推算朝向 */
function autoCalcYaw() {
  if (laneletId.value === null) return
  const dm = drawingManager.value
  if (!dm) return
  const dir = dm.getLaneletDirection(laneletId.value)
  if (dir) {
    // 红绿灯应朝向车流来向(即与车道方向相反,面向来车)
    const facingYaw = dir.yaw + Math.PI // 反方向
    let deg = (facingYaw * 180) / Math.PI
    while (deg > 180) deg -= 360
    while (deg < -180) deg += 360
    yawDeg.value = Math.round(deg)
    ElMessage.info(`已根据车道方向自动推算朝向: ${Math.round(deg)}°`)
    onYawPreview()
  }
}

/** 实时预览朝向变化 */
const previewingYaw = ref(false)
let previewTlId: number | null = null
let previewTimer: ReturnType<typeof setTimeout> | null = null

function onYawPreview() {
  // 只在已拾取位置后预览
  if (!position.value || !drawingManager.value) return
  previewingYaw.value = true
  // 防抖: 100ms 内只更新一次
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(() => {
    doPreview()
  }, 100)
}

function doPreview() {
  const dm = drawingManager.value
  if (!dm || !position.value) return
  const yawRad = (yawDeg.value * Math.PI) / 180
  // 如果还没有预览红绿灯,创建一个临时预览(用特殊 id -1)
  if (previewTlId === null) {
    previewTlId = -1
    dm.addTrafficLightMesh(
      -1,
      [position.value[0], position.value[1], position.value[2]],
      [0, 0, yawRad],
      state.value,
    )
  } else {
    // 已有预览,更新朝向
    dm.updateTrafficLightOrientation(-1, yawRad)
  }
}

/** 清除预览红绿灯 */
function clearPreview() {
  if (previewTlId !== null) {
    drawingManager.value?.removeTrafficLightMesh(-1)
    previewTlId = null
  }
  previewingYaw.value = false
}

onBeforeUnmount(() => {
  // 退出拾取模式,清空高亮
  cancelPick()
  if (selectedId.value !== null) {
    drawingManager.value?.highlightTrafficLight(selectedId.value, false)
  }
})
defineExpose({
  createForLanelet: (id: number | null) => { laneletId.value = id },
  cancelPick,
  hasGeometryDraft: computed(() => position.value !== null),
  reload: () => Promise.all([loadTrafficLights(), loadLanelets()]),
  removeById: (id: number) => {
    const entry = trafficLights.value.find(item => item.id === id)
    if (entry) return handleDelete(entry)
  },
})
</script>

<style scoped>

.traffic-light-panel {
  padding: 4px 0;
}

.section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--el-text-color-primary);
  margin-bottom: 8px;
}

.form-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.form-row.align-top {
  align-items: flex-start;
}

.form-row label {
  width: 56px;
  font-size: 12px;
  color: var(--el-text-color-regular);
  flex-shrink: 0;
  padding-top: 2px;
}

.form-row .el-select {
  flex: 1;
}

.pick-box {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.pick-coord {
  font-size: 12px;
  color: var(--el-text-color-primary);
  font-family: 'Consolas', 'Monaco', monospace;
  word-break: break-all;
}

.unit {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  flex-shrink: 0;
}

.yaw-control {
  display: flex;
  align-items: center;
  flex: 1;
  gap: 4px;
}

.create-btn {
  width: 100%;
  margin-bottom: 8px;
}

.hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-bottom: 8px;
}

.hint.info {
  color: var(--el-color-primary);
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

.list-actions {
  display: flex;
  gap: 4px;
}

.light-list {
  max-height: 220px;
  overflow-y: auto;
}

.light-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 4px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  cursor: pointer;
}

.light-item:hover {
  background: var(--el-fill-color-light);
}

.light-item.active {
  background: var(--el-color-primary-light-9);
  border-left: 3px solid var(--el-color-primary);
  padding-left: 1px;
}

.state-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  flex-shrink: 0;
  border: 1px solid rgba(0, 0, 0, 0.15);
  box-shadow: 0 0 4px rgba(0, 0, 0, 0.1);
}

.light-info {
  flex: 1;
  min-width: 0;
}

.light-title {
  font-size: 13px;
  color: var(--el-text-color-primary);
}

.light-state {
  color: var(--el-text-color-regular);
  margin-left: 4px;
}

.light-meta {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  margin-top: 2px;
}

.state-row {
  display: flex;
  gap: 8px;
}

.state-row .el-button {
  flex: 1;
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
