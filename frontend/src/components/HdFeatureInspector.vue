<template>
  <form class="feature-editor" :aria-label="`Edit ${FEATURE_LABELS[kind]}`" @submit.prevent="submit">
    <div class="title">
      <strong>{{ FEATURE_LABELS[kind] }}{{ feature ? ` #${feature.id}` : '' }}</strong>
      <el-button link size="small" :disabled="busy" @click="emit('close')">Clear</el-button>
    </div>
    <label>Name<input v-model="name" maxlength="100"></label>
    <template v-if="isArea || isPoint">
      <div v-if="!initialRing" class="actions">
        <el-button size="small" :disabled="picking" @click="pickGeometry">{{ isArea ? 'Pick Area Vertices' : 'Pick Position' }}</el-button>
        <el-button v-if="picking && isArea" size="small" :disabled="points.length < 3" @click="closeRing">Close Area</el-button>
        <el-button v-if="picking" size="small" link @click="cancelPick">Cancel Pick</el-button>
      </div>
      <p v-if="picking">{{ isArea ? `${points.length} vertices picked` : 'Click position on point cloud' }}</p>
      <p v-else-if="ring.length">{{ ring.length - 1 }} vertices · Closed</p>
      <p v-else-if="position">{{ position.map(value => value.toFixed(2)).join(', ') }}</p>
    </template>
    <label v-if="usesLanes">Linked Lanelets
      <el-select v-model="lanelets" size="small" multiple filterable collapse-tags placeholder="Select lanelets">
        <el-option v-for="id in laneOptions" :key="id" :label="`#${id}`" :value="id" />
      </el-select>
    </label>
    <label v-if="isArea || isPoint">Road Group
      <el-select v-model="roadGroup" clearable size="small" placeholder="Select road group">
        <el-option v-for="group in groups" :key="group.id" :label="label(group)" :value="group.id" />
      </el-select>
    </label>
    <template v-if="kind === 'road_group'">
      <label>Outer Boundaries
        <el-select v-model="boundaries" multiple filterable size="small" collapse-tags placeholder="Select boundaries">
          <el-option v-for="id in boundaryOptions" :key="id" :label="`#${id}`" :value="id" />
        </el-select>
      </label>
      <label>Reference Boundary
        <el-select v-model="referenceBoundary" clearable filterable size="small" placeholder="Select reference boundary">
          <el-option v-for="id in boundaryOptions" :key="id" :label="`#${id}`" :value="id" />
        </el-select>
      </label>
      <label>Driving Side<select v-model="drivingSide"><option value="right">Right-hand</option><option value="left">Left-hand</option></select></label>
    </template>
    <template v-if="kind === 'junction'">
      <fieldset v-for="(item, index) in connections" :key="index">
        <legend>Junction Connection</legend>
        <label v-for="field in connectionFields" :key="field.key">{{ field.label }}
          <el-select v-model="item[field.key]" size="small" filterable>
            <el-option v-for="id in laneOptions" :key="id" :label="`#${id}`" :value="id" />
          </el-select>
        </label>
        <label class="check"><input v-model="item.allowed" type="checkbox">Allowed</label>
        <el-button link size="small" @click="connections.splice(index, 1)">Remove Connection</el-button>
      </fieldset>
      <el-button size="small" @click="connections.push({ incoming_id: 0, connecting_id: 0, outgoing_id: 0, allowed: true })">Add Connection</el-button>
    </template>
    <template v-if="kind === 'speed_limit'">
      <label>Scope<select v-model="scope" @change="target = undefined"><option value="road_group">Road Group</option><option value="lanelet">Lanelet</option></select></label>
      <label>Target
        <el-select v-model="target" size="small" filterable placeholder="Select target">
          <el-option v-for="id in speedTargets" :key="id" :label="`#${id}`" :value="id" />
        </el-select>
      </label>
      <label>Speed Limit<input v-model.number="value" type="number" min="0.01" step="any" required></label>
      <label>Unit<select v-model="unit"><option>km/h</option><option>m/s</option><option>mph</option></select></label>
      <label>Direction<select v-model="direction"><option value="both">Both</option><option value="forward">Forward</option><option value="backward">Backward</option></select></label>
      <label>Start Station (m)<input v-model.number="start" type="number" min="0" step="any" required></label>
      <label>End Station (m)<input v-model.number="end" type="number" min="0.01" step="any" placeholder="Road end"></label>
    </template>
    <label v-if="kind === 'traffic_sign'">Speed Rule
      <el-select v-model="rule" clearable size="small" placeholder="Select rule">
        <el-option v-for="item in rules" :key="item.id" :label="label(item)" :value="item.id" />
      </el-select>
    </label>
    <template v-if="kind === 'signal_control'">
      <label>Traffic Light
        <el-select v-model="signal" size="small" filterable>
          <el-option v-for="id in lights" :key="id" :label="`#${id}`" :value="id" />
        </el-select>
      </label>
      <label>Stop Line
        <el-select v-model="stop" clearable size="small" filterable>
          <el-option v-for="id in stops" :key="id" :label="`#${id}`" :value="id" />
        </el-select>
      </label>
      <label>Crosswalk
        <el-select v-model="crosswalk" clearable size="small" filterable>
          <el-option v-for="item in crosswalks" :key="item.id" :label="label(item)" :value="item.id" />
        </el-select>
      </label>
    </template>
    <label>Extra Attributes<textarea v-model="attributes" rows="2" placeholder="One key=value per line"></textarea></label>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="actions">
      <el-button native-type="submit" size="small" type="primary" :disabled="picking" :loading="busy">Save Feature</el-button>
      <el-button v-if="feature" size="small" :disabled="busy" @click="remove">Delete Feature</el-button>
    </div>
  </form>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, type Ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { deleteHdFeature, listLanelets, listLinestrings, listStopLines, listTrafficLights, saveHdFeature, type MapPosition } from '../api'
import type { DrawingManager } from '../utils/DrawingManager'
import { AREA_KINDS, FEATURE_LABELS, POINT_KINDS, type FeatureInput, type FeatureKind, type FeatureRecord } from '../utils/hdFeatures'

const props = defineProps<{
  kind: FeatureKind; feature?: FeatureRecord; catalog: FeatureRecord[]
  initialRing?: MapPosition[]; initialLaneletIds?: number[]; initialBoundaryIds?: number[]
}>()
const emit = defineEmits<{ close: []; saved: [feature: FeatureRecord]; removed: [id: number] }>()
const manager = inject<Ref<DrawingManager | null>>('drawingManager', ref(null))
const viewer = inject<Ref<any>>('viewer', ref(null))
const isArea = AREA_KINDS.has(props.kind)
const isPoint = POINT_KINDS.has(props.kind)
const usesLanes = isArea || isPoint || props.kind === 'road_group' || props.kind === 'signal_control'
const initial = props.feature
const name = ref(initial?.name ?? '')
const attributes = ref(Object.entries(initial?.attrs ?? {}).map(([key,value]) => `${key}=${value}`).join('\n'))
const lanelets = ref([...(initial?.lanelet_ids ?? props.initialLaneletIds ?? [])])
const roadGroup = ref(initial?.road_group_id ?? undefined)
const boundaries = ref(initial?.boundary_ids ?? props.initialBoundaryIds ?? [])
const referenceBoundary = ref(initial?.reference_boundary_id ?? undefined)
const drivingSide = ref(initial?.driving_side ?? 'right')
const connections = ref(initial?.connections?.map(item => ({...item})) ?? [])
const ring = ref(initial?.ring ?? props.initialRing ?? [])
const position = ref(initial?.position)
const initialSpeedLanelet = props.kind === 'speed_limit' ? props.initialLaneletIds?.[0] : undefined
const scope = ref(initial?.scope ?? (initialSpeedLanelet === undefined ? 'road_group' : 'lanelet'))
const target = ref(initial?.target_id ?? initialSpeedLanelet)
const value = ref(initial?.value ?? 60)
const unit = ref(initial?.unit ?? 'km/h')
const direction = ref(initial?.direction ?? 'both')
const start = ref(initial?.start ?? 0)
const end = ref<number | string>(initial?.end ?? '')
const rule = ref(initial?.rule_id ?? undefined)
const signal = ref(initial?.signal_id)
const stop = ref(initial?.stop_line_id ?? undefined)
const crosswalk = ref(initial?.crosswalk_id ?? undefined)
const laneOptions = ref<number[]>([])
const boundaryOptions = ref<number[]>([])
const stops = ref<number[]>([])
const lights = ref<number[]>([])
const groups = computed(() => props.catalog.filter(feature => feature.kind === 'road_group'))
const rules = computed(() => props.catalog.filter(feature => feature.kind === 'speed_limit'))
const crosswalks = computed(() => props.catalog.filter(feature => feature.kind === 'crosswalk'))
const speedTargets = computed(() => scope.value === 'lanelet' ? laneOptions.value : groups.value.map(group => group.id))
const connectionFields = [
  {key:'incoming_id', label:'入口车道'}, {key:'connecting_id', label:'连接车道'}, {key:'outgoing_id', label:'出口车道'},
] as const
const label = (item: FeatureRecord) => `#${item.id} ${item.name}`.trim()
const busy = ref(false)
const error = ref('')
const picking = ref(false)
const points = ref<MapPosition[]>([])

onMounted(async () => {
  const results = await Promise.allSettled([listLanelets(), listLinestrings(), listStopLines(), listTrafficLights()])
  if (results[0].status === 'fulfilled') laneOptions.value = results[0].value.map((item: {id:number}) => item.id)
  if (results[1].status === 'fulfilled') boundaryOptions.value = results[1].value.map(item => item.id)
  if (results[2].status === 'fulfilled') stops.value = results[2].value.map(item => item.id)
  if (results[3].status === 'fulfilled') lights.value = results[3].value.map(item => item.id)
})

function pickGeometry() {
  const editor = manager.value
  if (!editor || !viewer.value?.scene.pointclouds.some((cloud: any) => cloud.visible)) {
    error.value = '请先显示可拾取的点云'
    return
  }
  error.value = ''
  picking.value = true
  points.value = []
  editor.onPointPicked = ({x,y,z}) => {
    if (isArea) {
      points.value.push([x,y,z])
      editor.showFeatureDraft(points.value)
      editor.startPicking()
    } else {
      position.value = [x,y,z]
      cancelPick()
      editor.showFeatureDraft([position.value])
    }
  }
  editor.startPicking()
}

function cancelPick() {
  const editor = manager.value
  if (editor && picking.value) {
    editor.stopPicking()
    editor.onPointPicked = undefined
  }
  picking.value = false
  editor?.showFeatureDraft()
}

function closeRing() {
  if (points.value.length < 3) return
  ring.value = [...points.value, points.value[0]]
  cancelPick()
  manager.value?.showFeatureDraft(ring.value)
}

onBeforeUnmount(cancelPick)

function payload(): FeatureInput {
  const attrs: Record<string,string> = {}
  for (const line of attributes.value.split('\n')) {
    if (!line.trim()) continue
    const equals = line.indexOf('=')
    if (equals < 1 || !line.slice(0,equals).trim()) throw new Error('附加属性格式应为 名称=值')
    attrs[line.slice(0,equals).trim()] = line.slice(equals + 1).trim()
  }
  const base = {kind: props.kind, name: name.value.trim(), attrs}
  if (isArea) {
    if (ring.value.length < 4) throw new Error('请先拾取区域顶点并闭合外环')
    return {...base, ring: ring.value, lanelet_ids: lanelets.value, road_group_id: roadGroup.value ?? null,
      connections: props.kind === 'junction' ? connections.value : []}
  }
  if (isPoint) {
    if (!position.value) throw new Error('请先拾取位置')
    return {...base, position: position.value, lanelet_ids: lanelets.value, road_group_id: roadGroup.value ?? null,
      rule_id: rule.value ?? null}
  }
  if (props.kind === 'road_group') {
    return {...base, lanelet_ids: lanelets.value, boundary_ids: boundaries.value, reference_boundary_id: referenceBoundary.value ?? null, driving_side: drivingSide.value}
  }
  if (props.kind === 'signal_control') {
    return {...base, signal_id: signal.value, lanelet_ids: lanelets.value, stop_line_id: stop.value ?? null, crosswalk_id: crosswalk.value ?? null}
  }
  return {...base, scope: scope.value, target_id: target.value, value: value.value, unit: unit.value,
    direction: direction.value, start: start.value, end: end.value === '' ? null : Number(end.value)}
}

async function submit() {
  error.value = ''
  busy.value = true
  try {
    emit('saved', await saveHdFeature(payload(), initial?.id))
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '保存要素失败'
  } finally {
    busy.value = false
  }
}

async function remove() {
  if (!initial) return
  try {
    await ElMessageBox.confirm(`删除${FEATURE_LABELS[props.kind]} #${initial.id}？`, '确认删除', {type:'warning'})
  } catch {
    return
  }
  busy.value = true
  try {
    await deleteHdFeature(initial.id)
    emit('removed', initial.id)
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '删除要素失败'
  } finally {
    busy.value = false
  }
}
const hasGeometryDraft = computed(() => (picking.value && points.value.length > 0) ||
  (ring.value.length > 0 && ring.value !== initial?.ring) || position.value !== initial?.position)
defineExpose({ remove, cancelPick, hasGeometryDraft, busy })
</script>

<style scoped>
.feature-editor { display: grid; gap: 8px; margin-bottom: 12px; font-size: 12px; }
.title, .actions { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.actions { justify-content: flex-start; flex-wrap: wrap; }
.actions .el-button { margin: 0; }
label { display: grid; gap: 4px; }
label.check { display: flex; align-items: center; }
input, textarea, select {
  min-width: 0; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color); border-radius: 4px; padding: 4px 6px; font: inherit;
}
input[type="checkbox"] { accent-color: var(--el-color-primary); }
fieldset { display: grid; gap: 6px; padding: 8px; min-width: 0; border: 1px solid var(--el-border-color); }
[role="alert"] { color: var(--el-color-danger); }
p { margin: 0; color: var(--workspace-muted); }
</style>
