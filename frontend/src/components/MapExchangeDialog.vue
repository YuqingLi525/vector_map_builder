<template>
  <el-dialog :model-value="true" :title="title" width="min(600px, 94vw)"
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy" @close="close">
    <fieldset class="exchange-fields" :disabled="busy">
      <label>Select File <input type="file" :accept="accept" @change="chooseFile"></label>
      <template v-if="isMap">
        <div class="frame-fields">
          <label>Origin Lat <input v-model="lat" type="number" min="-80" max="84" step="any" @input="invalidate"></label>
          <label>Origin Lon <input v-model="lon" type="number" min="-180" max="179.999999999" step="any" @input="invalidate"></label>
          <label>Elevation (m) <input v-model="alt" type="number" step="any" @input="invalidate"></label>
          <label>Projection <select v-model="projector" @change="invalidate">
            <option value="utm">UTM</option><option v-if="mode === 'lanelet2' && mgrs" value="mgrs">MGRS</option>
          </select></label>
        </div>
        <label class="check"><input v-model="confirmed" type="checkbox" @change="invalidate">Confirm imported map uses the coordinate frame above</label>
      </template>
      <label v-else-if="mode === 'trajectory'" class="check"><input v-model="confirmed" type="checkbox">
        Confirm CSV uses local XYZ coordinates in meters for this project
      </label>
      <template v-else>
        <label>Linked Point Cloud <select v-model="dataset" @change="invalidate">
          <option disabled value="">Select ready point cloud</option>
          <option v-for="cloud in clouds" :key="cloud.name" :value="cloud.name">{{ cloud.name }}</option>
        </select></label>
        <el-button v-if="dataset" size="small" link @click="savedIndex">View Saved Index</el-button>
      </template>
    </fieldset>
    <p v-if="error" class="message error" role="alert">{{ error }}</p>
    <p v-if="message" class="message" role="status">{{ message }}</p>
    <section v-if="report" class="report" aria-label="Map Import Preflight">
      <h3>Map Import Preflight</h3>
      <p>{{ report.filename }} · {{ report.format === 'lanelet2' ? 'Lanelet2 OSM' : 'OpenDRIVE 1.7' }}</p>
      <p>Current Origin {{ frameText(report.current_frame) }}</p>
      <p>Import Origin {{ frameText(report.frame) }}</p>
      <p v-if="report.geo_reference" class="projection">{{ report.geo_reference }}</p>
      <p v-if="report.max_plan_error_m != null">Max Planimetric Error {{ report.max_plan_error_m }} m</p>
      <dl v-if="report.counts" class="counts">
        <template v-for="(label, key) in countLabels" :key="key">
          <dt>{{ label }}</dt><dd>{{ report.current_counts[key] ?? 0 }} → {{ report.counts[key] ?? 0 }}</dd>
        </template>
      </dl>
      <ul v-if="report.blockers.length" class="error"><li v-for="issue in report.blockers" :key="issue">{{ issue }}</li></ul>
      <ul v-if="report.differences?.length"><li v-for="issue in report.differences" :key="issue">{{ issue }}</li></ul>
      <p v-if="report.has_unsaved_edits || hasDraft" class="error">You have unsaved edits. Finish drawing first to preserve drafts in the backup.</p>
      <details v-if="report.source_ids && Object.keys(report.source_ids).length">
        <summary>Source ID Mapping</summary>
        <pre>{{ JSON.stringify(report.source_ids, null, 2) }}</pre>
      </details>
      <el-button link size="small" @click="downloadImportReport(report)">Download Preflight Report</el-button>
    </section>
    <section v-if="index" class="report" aria-label="PCD Tile Index">
      <h3>Tile Index</h3>
      <p>{{ index.dataset }} · Grid {{ index.x_resolution }} × {{ index.y_resolution }} m</p>
      <p>Matched {{ index.counts.matched }} · Missing {{ index.counts.missing }} · Conflict {{ index.counts.conflict }}</p>
      <ul class="tile-list" tabindex="0">
        <li v-for="(tile, i) in index.tiles" :key="i">{{ tile.filename }} · [{{ tile.index.join(', ') }}] · {{ statusLabels[tile.status] }}</li>
      </ul>
    </section>
    <template #footer>
      <el-button :disabled="busy" @click="close">{{ message ? 'Close' : 'Cancel' }}</el-button>
      <el-button v-if="mode === 'trajectory'" type="primary" :loading="busy" :disabled="!file || !confirmed"
        @click="saveTrajectory">Import Trajectory</el-button>
      <template v-else>
        <el-button :loading="busy" :disabled="!file || (isMap ? !confirmed || !validFrame : !dataset)" @click="preview">Preflight</el-button>
        <template v-if="report?.candidate_id">
          <el-button v-if="report.has_unsaved_edits" :loading="busy" @click="commit('save')">Backup &amp; Replace</el-button>
          <el-button type="primary" :loading="busy" @click="commit(report.has_unsaved_edits || hasDraft ? 'discard' : 'replace')">
            {{ report.has_unsaved_edits || hasDraft ? 'Discard Edits & Replace' : 'Confirm Replace' }}
          </el-button>
        </template>
        <el-button v-if="preparedIndex && index && !index.counts.conflict" type="primary" :loading="busy"
          @click="saveIndex">Confirm Link</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import {
  cancelMapImport, commitMapImport, downloadImportReport, getOrigin, importPcdIndex, importTrajectory,
  preflightMapImport, readPcdIndex, type MapImportDecision, type MapImportFormat, type MapImportReport,
  type PcdIndexReport, type PointCloudItem, type ImportFrame,
} from '../api'

export type MapExchangeMode = MapImportFormat | 'trajectory' | 'pcd-meta'
const props = defineProps<{ mode: MapExchangeMode; clouds: PointCloudItem[]; activeCloud: string; hasDraft: boolean }>()
const emit = defineEmits<{ close: []; imported: [backup: string | null]; trajectory: [id: string] }>()
const titles = {'lanelet2': 'Import Lanelet2 Map', 'opendrive': 'Import OpenDRIVE Map', 'trajectory': 'Import Trajectory', 'pcd-meta': 'Import PCD Map Meta'}
const extensions = {lanelet2: '.osm', opendrive: '.xodr,.opendrive', trajectory: '.csv', 'pcd-meta': '.yaml,.yml'}
const title = computed(() => titles[props.mode])
const accept = computed(() => extensions[props.mode])
const isMap = computed(() => props.mode === 'lanelet2' || props.mode === 'opendrive')
const file = shallowRef<File>()
const report = shallowRef<MapImportReport>()
const index = shallowRef<PcdIndexReport>()
const preparedIndex = ref(false)
const confirmed = ref(false)
const busy = ref(false)
const error = ref('')
const message = ref('')
const dataset = ref(props.activeCloud || (props.clouds.length === 1 ? props.clouds[0].name : ''))
const lat = ref<string | number>('')
const lon = ref<string | number>('')
const alt = ref<string | number>('')
const projector = ref('utm')
const mgrs = ref(false)
const validFrame = computed(() => [lat.value, lon.value, alt.value].every(value => value !== '' && Number.isFinite(Number(value))))
const statusLabels = {matched: 'Matched', missing: 'Missing', conflict: 'Conflict'}
const countLabels = {linestrings: 'LineStrings', lanelets: 'Lanelets', regulatory_elements: 'Regulatory Elements',
  signals: 'Signals', directional_markings: 'Directional Markings', features: 'Map Features'}

onMounted(async () => {
  if (!isMap.value) return
  try {
    const origin = await getOrigin()
    mgrs.value = origin.mgrs_available
    projector.value = props.mode === 'lanelet2' && origin.projector_type === 'mgrs' && mgrs.value ? 'mgrs' : 'utm'
    if (origin.confirmed) {
      lat.value = origin.lat
      lon.value = origin.lon
      alt.value = origin.alt
    }
  } catch (failure) { setError(failure) }
})

function setError(failure: unknown) {
  error.value = failure instanceof Error ? failure.message : '文件操作失败'
}
function frameText(frame: ImportFrame) {
  return `${frame.lat} / ${frame.lon} / ${frame.alt} m · ${frame.projector.toUpperCase()}${frame.confirmed ? '' : '（未确认）'}`
}
function invalidate() {
  const candidate = report.value?.candidate_id
  report.value = undefined
  index.value = undefined
  preparedIndex.value = false
  error.value = ''
  message.value = ''
  if (candidate) void cancelMapImport(candidate).catch(() => {})
}
function chooseFile(event: Event) {
  invalidate()
  file.value = (event.target as HTMLInputElement).files?.[0]
}
function close() {
  if (busy.value) return
  invalidate()
  emit('close')
}
onUnmounted(invalidate)

async function preview() {
  if (!file.value || busy.value) return
  invalidate()
  busy.value = true
  try {
    if (props.mode === 'lanelet2' || props.mode === 'opendrive') {
      report.value = await preflightMapImport(file.value, props.mode, {
        lat: Number(lat.value), lon: Number(lon.value), alt: Number(alt.value), projector: projector.value, confirmed: confirmed.value,
      })
    } else {
      index.value = await importPcdIndex(file.value, dataset.value, false)
      preparedIndex.value = true
    }
  } catch (failure) { setError(failure) }
  finally { busy.value = false }
}

async function commit(decision: MapImportDecision) {
  const candidate = report.value?.candidate_id
  if (!candidate || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await commitMapImport(candidate, decision)
    report.value = undefined
    emit('imported', result.backup)
  } catch (failure) { setError(failure) }
  finally { busy.value = false }
}

async function savedIndex() {
  invalidate()
  busy.value = true
  try { index.value = await readPcdIndex(dataset.value) }
  catch (failure) { setError(failure) }
  finally { busy.value = false }
}

async function saveIndex() {
  if (!file.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    index.value = await importPcdIndex(file.value, dataset.value, true)
    preparedIndex.value = false
    message.value = '已保存点云分块索引'
  } catch (failure) { setError(failure) }
  finally { busy.value = false }
}

async function saveTrajectory() {
  if (!file.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await importTrajectory(file.value, confirmed.value)
    emit('trajectory', result.id)
  } catch (failure) { setError(failure) }
  finally { busy.value = false }
}
</script>

<style scoped>
.exchange-fields { display: grid; gap: 10px; border: 0; min-width: 0; }
.exchange-fields label { display: grid; gap: 4px; }
.exchange-fields .check { display: flex; align-items: center; gap: 6px; }
.frame-fields, .counts { display: grid; gap: 8px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.exchange-fields input:not([type='checkbox']), .exchange-fields select {
  width: 100%; padding: 5px; border: 1px solid var(--workspace-border); border-radius: 4px; color: inherit;
}
.exchange-fields input[type='checkbox'] { accent-color: var(--workspace-accent); }
.report { margin-top: 12px; display: grid; gap: 6px; max-height: 44vh; overflow: auto; overflow-wrap: anywhere; }
.report ul { padding-left: 20px; }
.report pre, .tile-list { max-height: 180px; overflow: auto; }
.projection { color: var(--workspace-muted); }
.message { margin-top: 10px; }
.error { color: #a6312d; }
</style>
