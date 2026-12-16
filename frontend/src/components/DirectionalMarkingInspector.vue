<template>
  <form aria-label="Edit Directional Marking" class="marking-form" @submit.prevent="emit('save')">
    <label>
      Direction
      <select :value="marking.direction" :disabled="busy"
        @change="emit('change', { direction: ($event.target as HTMLSelectElement).value as MarkingDirection })">
        <option v-for="(label, key) in MARKING_DIRECTIONS" :key="key" :value="key">{{ label }}</option>
      </select>
    </label>
    <label v-for="field in dimensions" :key="field.key">
      {{ field.label }}
      <input type="number" :value="String(Number(marking[field.key].toFixed(6)))" :disabled="busy" step="any" required
        @input="emit('change', { [field.key]: ($event.target as HTMLInputElement).valueAsNumber })">
    </label>
    <p v-if="!ready">Click a second point on the canvas to set the arrow heading.</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="marking-buttons">
      <el-button native-type="submit" type="primary" size="small" :disabled="!ready" :loading="busy">Save Marking</el-button>
      <el-button v-if="saved" size="small" :disabled="busy" @click="emit('remove')">Delete Marking</el-button>
      <el-button v-else size="small" :disabled="busy" @click="emit('cancel')">Cancel</el-button>
    </div>
  </form>
</template>

<script setup lang="ts">
import type { DirectionalMarkingInput, MarkingDirection } from '../api'
import { MARKING_DIRECTIONS } from '../utils/directionalMarking'

defineProps<{ marking: DirectionalMarkingInput; ready: boolean; busy: boolean; saved: boolean; error: string }>()
const emit = defineEmits<{ change: [patch: Partial<DirectionalMarkingInput>]; save: []; remove: []; cancel: [] }>()
const dimensions = [
  { key: 'heading_deg', label: 'Heading (°, North = 0°)' },
  { key: 'length', label: 'Length (m)' },
  { key: 'width', label: 'Width (m)' },
] as const
</script>

<style scoped>
.marking-form { display: grid; gap: 8px; padding: 8px 0 12px; font-size: 12px; }
label { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 105px); align-items: center; gap: 6px; }
select, input {
  min-width: 0; width: 100%; color: var(--el-text-color-primary); background: var(--el-fill-color-lighter);
  border: 1px solid var(--el-border-color); border-radius: 4px; padding: 4px 6px;
}
p { color: var(--workspace-muted); }
[role="alert"] { color: var(--el-color-danger); }
.marking-buttons { display: flex; flex-wrap: wrap; gap: 6px; }
.marking-buttons .el-button { margin: 0; }
</style>
