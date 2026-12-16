<template>
  <section v-if="commands.length || error" class="selection-commands" aria-label="Selection Commands">
    <h3>Selection Commands</h3>
    <div v-if="commands.length" class="command-buttons">
      <el-button
        v-for="item in commands" :key="item.command" size="small"
        :type="item.command === active?.command ? 'primary' : 'default'"
        :plain="item.command === active?.command"
        :aria-expanded="item.fields?.length ? item.command === active?.command : undefined"
        :title="item.orderHint ? `${item.orderHint} · ${orderedIds}` : undefined"
        :disabled="busy" @click="choose(item)"
      >
        {{ item.label }}
      </el-button>
    </div>
    <form v-if="active" ref="optionsForm" class="command-form" :aria-label="active.label" @submit.prevent="submit">
      <p v-if="active.orderHint" class="order-hint">
        {{ active.orderHint }} <span :title="orderedIds">{{ orderedIds }}</span>
      </p>
      <div class="command-fields">
        <label v-for="field in active.fields" :key="field">
          {{ selectionCommandFields[field].label }}
          <input
            v-if="selectionCommandFields[field].type === 'number'"
            v-model.number="values[field]" type="number" step="any" min="0" :disabled="busy"
          >
          <select v-else v-model="values[field]" :disabled="busy">
            <option v-for="(label, value) in choices(field)" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
      </div>
      <div class="command-buttons">
        <el-button type="primary" size="small" native-type="submit" :disabled="busy || !requestOptions">Apply</el-button>
        <el-button size="small" :disabled="busy" @click="closeForm">Cancel</el-button>
      </div>
    </form>
    <p v-if="error" class="command-error" role="alert">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  getSelectionCommands,
  getSelectionCommandOptions,
  selectionCommandFields,
  type SelectionCommand,
  type SelectionCommandItem,
  type SelectionCommandName,
  type SelectionCommandRequest,
} from '../utils/selectionCommands'

const props = defineProps<{
  selection: readonly SelectionCommandItem[]
  busy: boolean
  available?: readonly string[]
  error?: string
}>()
const emit = defineEmits<{ request: [request: SelectionCommandRequest] }>()

type Field = keyof typeof selectionCommandFields
const selectionLabels: Record<string, string> = {
  point: 'Vertex', line: 'LineString', polygon: 'Polygon', area: 'Area', lanelet: 'Lanelet',
}
const commands = computed(() => getSelectionCommands(props.selection, props.available))
const selectionKey = computed(() => props.selection.map(item => `${item.kind}:${item.id}`).join('|'))
const orderedIds = computed(() => props.selection
  .map(item => `${selectionLabels[item.kind] ?? item.kind} #${item.id}`).join(' → '))
const activeName = ref<SelectionCommandName>()
const active = computed(() => commands.value.find(item => item.command === activeName.value))
const values = ref<Partial<Record<Field, string | number>>>({})
const requestOptions = computed(() => active.value ? getSelectionCommandOptions(active.value, values.value) : null)
const optionsForm = ref<HTMLFormElement>()

watch(selectionKey, closeForm)
watch(active, item => { if (!item) closeForm() })

function choices(field: Field) {
  const specification = selectionCommandFields[field]
  return specification.type === 'select' ? specification.options : {}
}

function closeForm() {
  activeName.value = undefined
  values.value = {}
}

function choose(item: SelectionCommand) {
  if (props.busy) return
  if (item.command === activeName.value) {
    closeForm()
  } else if (item.fields?.length) {
    const defaults: typeof values.value = {}
    for (const field of item.fields) defaults[field] = selectionCommandFields[field].defaultValue
    values.value = defaults
    activeName.value = item.command
    void nextTick(() => optionsForm.value?.querySelector<HTMLElement>('input, select')?.focus())
  } else {
    closeForm()
    emit('request', { command: item.command, options: {} })
  }
}

function submit() {
  const item = active.value
  const options = requestOptions.value
  if (props.busy || !item || !options) return
  emit('request', { command: item.command, options })
}
</script>

<style scoped>
.selection-commands {
  display: grid;
  gap: 8px;
  margin-block: 10px;
  padding: 8px;
  border: 1px solid var(--workspace-border);
  border-radius: 6px;
  font-size: 12px;
}
.selection-commands h3, .selection-commands p { margin: 0; }
.selection-commands h3 { font-size: 12px; }
.command-buttons { display: flex; flex-wrap: wrap; gap: 6px; }
.command-buttons :deep(.el-button) { margin-left: 0; }
.command-form {
  display: grid;
  gap: 8px;
  border-top: 1px solid var(--workspace-border);
  padding-top: 8px;
}
.command-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.command-fields label { display: grid; gap: 4px; }
.command-fields :is(input, select) {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 4px;
  border: 1px solid var(--workspace-border);
  border-radius: 4px;
  color: inherit;
  font: inherit;
}
.order-hint { color: var(--workspace-muted); min-width: 0; }
.order-hint span {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.command-error { color: var(--el-color-danger); overflow-wrap: anywhere; }
</style>
