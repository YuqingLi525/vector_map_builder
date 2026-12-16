<template>
  <el-dialog :model-value="true" title="Export Map" width="min(650px, 94vw)" @close="emit('close')">
    <section class="export-options">
      <fieldset class="formats">
        <legend>Export Format</legend>
        <label><input v-model="format" type="radio" value="lanelet2" :disabled="busy">Lanelet2 (.osm)</label>
        <label><input v-model="format" type="radio" value="opendrive" :disabled="busy">OpenDRIVE 1.7 (.xodr)</label>
      </fieldset>
      <details v-if="origin" class="export-origin">
        <summary>Project Coordinate Origin</summary>
        <div class="coordinates">
          <label>Latitude<input v-model.number="origin.lat" type="number" step="any"></label>
          <label>Longitude<input v-model.number="origin.lon" type="number" step="any"></label>
          <label>Elevation (m)<input v-model.number="origin.alt" type="number" step="any"></label>
        </div>
        <el-button size="small" :loading="savingOrigin" :disabled="busy" @click="confirmOrigin">Confirm Origin</el-button>
      </details>
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="report">
        <p>Map Revision {{ report.revision }}</p>
        <ul class="report-items">
          <li v-for="(item, index) in report.items" :key="index" :data-status="item.status">
            <strong>{{ statusLabels[item.status] }}</strong>
            <span>{{ item.object_id === undefined ? '' : `#${item.object_id} · ` }}{{ item.message }}</span>
          </li>
        </ul>
        <label v-if="report.confirmation_required && !report.blocked">
          <input v-model="confirmed" type="checkbox" :disabled="busy">Accept approximations, extensions, and sidecar records in the report
        </label>
      </template>
      <div v-if="result" class="downloads" aria-live="polite">
        <a :href="result.download_url" download>Download {{ result.filename }}</a>
        <a v-if="result.report_url" :href="result.report_url" download>Download Preflight &amp; Mapping Report</a>
      </div>
    </section>
    <template #footer>
      <el-button :loading="busy && !report" :disabled="savingOrigin" @click="preflight">Preflight</el-button>
      <el-button type="primary"
        :disabled="!report || report.blocked || (report.confirmation_required && !confirmed) || !!result || savingOrigin"
        :loading="busy && !!report" @click="download">Export File</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { exportMapFormat, getExportPreflight, getOrigin, setOrigin,
  type ExportFormat, type ExportReport, type ExportResult, type OriginConfig } from '../api'

const props = defineProps<{ initialFormat?: ExportFormat }>()
const emit = defineEmits<{ close: []; originChanged: [] }>()
const format = ref<ExportFormat>(props.initialFormat ?? 'lanelet2')
const origin = ref<OriginConfig>()
const report = ref<ExportReport>()
const result = ref<ExportResult>()
const confirmed = ref(false)
const error = ref('')
const busy = ref(false)
const savingOrigin = ref(false)
const statusLabels = { native: 'Native', extension: 'Extension', approximation: 'Approx.', sidecar: 'Sidecar', blocked: 'Blocked' }

function reset() {
  report.value = undefined
  result.value = undefined
  confirmed.value = false
  error.value = ''
}

watch(format, reset)
onMounted(async () => {
  try { origin.value = await getOrigin() } catch { /* Export preflight reports missing CRS. */ }
})

async function confirmOrigin() {
  if (!origin.value || savingOrigin.value) return
  const { lat, lon, alt, projector_type: projector } = origin.value
  reset()
  if (![lat, lon, alt].every(Number.isFinite)) {
    error.value = 'Please enter valid latitude, longitude, and elevation'
    return
  }
  savingOrigin.value = true
  try {
    origin.value = await setOrigin(lat, lon, alt, projector)
    emit('originChanged')
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Failed to update project origin'
  } finally {
    savingOrigin.value = false
  }
}

async function preflight() {
  if (busy.value) return
  reset()
  busy.value = true
  try {
    report.value = await getExportPreflight(format.value)
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Preflight failed'
  } finally {
    busy.value = false
  }
}

async function download() {
  if (!report.value || busy.value || report.value.blocked) return
  error.value = ''
  busy.value = true
  try {
    result.value = await exportMapFormat(report.value.format, report.value.revision, confirmed.value)
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Export failed'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.export-options { display: grid; gap: 10px; }
.formats { display: flex; flex-wrap: wrap; gap: 10px 18px; padding: 8px; border: 1px solid var(--el-border-color); }
label { display: flex; align-items: center; gap: 6px; }
input { accent-color: var(--el-color-primary); }
summary { cursor: pointer; }
.coordinates { display: flex; flex-wrap: wrap; gap: 8px; padding: 8px 0; }
.coordinates input { width: 110px; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter); border: 1px solid var(--el-border-color); }
.report-items { display: grid; gap: 6px; max-height: 16rem; overflow: auto; padding: 8px; border: 1px solid var(--el-border-color); list-style: none; }
.report-items li { display: grid; grid-template-columns: 3.5rem auto; gap: 6px; }
.report-items li[data-status=blocked], [role=alert] { color: var(--el-color-danger); }
.downloads { display: flex; flex-wrap: wrap; gap: 14px; }
.downloads a { color: var(--el-color-primary); }
</style>
