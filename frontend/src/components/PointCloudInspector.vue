<template>
  <section class="cloud-inspector">
    <template v-if="mode === 'attributes'">
      <strong class="cloud-title">{{ cloud.name }}</strong>
      <label>
        Color by
        <select :value="color" @change="emit('color', ($event.target as HTMLSelectElement).value as CloudColor)">
          <option value="original" :disabled="!cloud.attributes?.color">RGBA</option>
          <option value="intensity" :disabled="!cloud.attributes?.intensity">Intensity</option>
          <option value="height">Elevation</option>
        </select>
      </label>
      <div v-if="color === 'intensity' && cloud.attributes?.intensity" class="intensity-controls">
        <p>Source intensity {{ cloud.attributes.intensity.range.join(' to ') }}</p>
        <div class="range-fields">
          <label v-for="(label, index) in intensityLabels" :key="label">
            {{ label }}
            <input type="number" step="any" :value="draft[index]" :aria-invalid="invalid"
              @input="updateRange(index, ($event.target as HTMLInputElement).valueAsNumber)">
          </label>
        </div>
        <p v-if="invalid" role="alert">Enter a valid range with the minimum no greater than the maximum.</p>
        <el-button link size="small" @click="resetRange">Reset intensity</el-button>
      </div>
    </template>
    <template v-else>
      <label>
        Point size {{ pointSize }} px
        <input type="range" min="1" max="12" step="0.5" :value="pointSize"
          @input="emit('size', ($event.target as HTMLInputElement).valueAsNumber)">
      </label>
      <label>
        Transparency {{ Math.round((1 - opacity) * 100) }}%
        <input type="range" min="0" max="100" step="5" :value="Math.round((1 - opacity) * 100)"
          @input="emit('opacity', 1 - ($event.target as HTMLInputElement).valueAsNumber / 100)">
      </label>
      <label>
        Gamma {{ gamma.toFixed(2) }}
        <input type="range" min="0.1" max="3" step="0.05" :value="gamma" :disabled="color !== 'intensity'"
          @input="emit('gamma', ($event.target as HTMLInputElement).valueAsNumber)">
      </label>
      <small v-if="color !== 'intensity'">Gamma applies to intensity coloring.</small>
      <fieldset v-if="cloud.attributes?.label" class="filter-section ground-controls">
        <legend>Ground classification</legend>
        <label>
          Ground labels
          <input v-model="ground" type="text" placeholder="Comma-separated integers">
        </label>
        <label>
          Non-ground labels
          <input v-model="nonGround" type="text" placeholder="Comma-separated integers">
        </label>
        <div>
          <el-button size="small" @click="saveLabels">Apply mapping</el-button>
          <el-button v-if="mapping" link size="small" @click="resetLabels">Clear mapping</el-button>
        </div>
        <p v-if="labelError" role="alert">Enter two groups of integer labels with no overlap.</p>
        <p v-else-if="!mapping">Set a label mapping to filter by ground class. Unknown labels appear in All points.</p>
        <label>
          Show points
          <select :value="filter" :disabled="!mapping"
            @change="emit('filter', ($event.target as HTMLSelectElement).value as GroundFilter)">
            <option value="all">All points</option>
            <option value="ground">Ground only</option>
            <option value="nonGround">Non-ground only</option>
          </select>
        </label>
      </fieldset>
    </template>
  </section>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import type { PointCloudItem } from '../api'
import {
  parseGroundLabels, type CloudColor, type GroundFilter, type GroundLabels, type IntensityRange,
} from '../utils/pointCloudDisplay'

const props = defineProps<{
  cloud: PointCloudItem; mode: 'attributes' | 'filters'; color: CloudColor
  pointSize: number; range: IntensityRange; opacity: number; gamma: number
  mapping: GroundLabels | null; filter: GroundFilter
}>()
const emit = defineEmits<{
  size: [value: number]
  color: [value: CloudColor]
  opacity: [value: number]
  gamma: [value: number]
  range: [value: IntensityRange]
  mapping: [value: GroundLabels | null]
  filter: [value: GroundFilter]
}>()

const intensityLabels = ['Minimum intensity', 'Maximum intensity']
const draft = ref<IntensityRange>([...props.range])
const invalid = ref(false)
const ground = ref(props.mapping ? [...props.mapping.ground].join(', ') : '')
const nonGround = ref(props.mapping ? [...props.mapping.nonGround].join(', ') : '')
const labelError = ref(false)

watch(() => props.mapping, labels => {
  ground.value = labels ? [...labels.ground].join(', ') : ''
  nonGround.value = labels ? [...labels.nonGround].join(', ') : ''
})

watch(() => props.range, range => {
  draft.value = [...range]
  invalid.value = false
})

function updateRange(index: number, value: number) {
  draft.value[index] = value
  const [min, max] = draft.value
  invalid.value = !Number.isFinite(min) || !Number.isFinite(max) || min > max || !Number.isFinite(max - min)
  if (!invalid.value) emit('range', [min, max])
}

function resetRange() {
  const intensity = props.cloud.attributes?.intensity
  if (intensity) emit('range', [...intensity.range])
}

function saveLabels() {
  const mapping = parseGroundLabels(ground.value, nonGround.value)
  labelError.value = mapping === null
  if (mapping) emit('mapping', mapping)
}

function resetLabels() {
  ground.value = ''
  nonGround.value = ''
  labelError.value = false
  emit('mapping', null)
}
</script>

<style scoped>
.cloud-inspector { display: grid; gap: 10px; }
.range-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.cloud-title { overflow-wrap: anywhere; }
label { display: grid; gap: 5px; font-size: 12px; }
input[type="range"] { grid-column: 1 / -1; width: 100%; margin: 0; accent-color: var(--el-color-primary); }
select, input[type="number"], input[type="text"] {
  min-width: 0; width: 100%; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color); border-radius: 4px; padding: 4px 6px;
}
.filter-section { min-width: 0; border: 0; border-top: 1px solid var(--workspace-border); padding-top: 5px; }
.filter-section legend { padding-right: 5px; font-weight: 600; }
.intensity-controls, .filter-section, small { color: var(--el-text-color-secondary); font-size: 12px; }
.ground-controls { display: grid; gap: 8px; }
.cloud-inspector p { margin: 0 0 6px; }
.cloud-inspector [role="alert"] { color: var(--el-color-danger); margin: 6px 0; }
</style>
