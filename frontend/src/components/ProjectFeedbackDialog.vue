<template>
  <el-dialog :model-value="true" :title="`Review Feedback · ${project.name}`" width="min(610px, 94vw)" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving" @close="emit('close')">
    <form class="feedback-form" @submit.prevent="submit">
      <label for="project-feedback">Requested Changes</label>
      <textarea id="project-feedback" v-model="content" rows="3" maxlength="2000" :disabled="saving" required />
      <el-button size="small" native-type="submit" type="primary" :disabled="!content.trim() || loading || saving"
        :loading="adding">Submit Feedback</el-button>
    </form>
    <p v-if="error" role="alert" class="feedback-error">
      {{ error }}
      <el-button v-if="loadFailed" link size="small" @click="load">Retry</el-button>
    </p>
    <p v-if="loading" role="status">Loading feedback…</p>
    <p v-else-if="!loadFailed && !items.length" class="feedback-empty">No feedback yet.</p>
    <ol v-if="items.length" class="feedback-list" aria-label="Feedback History">
      <li v-for="item in orderedItems" :key="item.id">
        <div class="feedback-meta">
          <strong>{{ item.resolved_at ? 'Resolved' : 'Pending' }}</strong>
          <time :datetime="item.created_at">{{ projectTime(item.created_at) }}</time>
        </div>
        <p>{{ item.content }}</p>
        <p v-if="item.resolved_at" class="feedback-meta">Resolved {{ projectTime(item.resolved_at) }}</p>
        <el-button v-else size="small" :disabled="saving" :loading="resolving === item.id"
          @click="resolve(item.id)">Mark Resolved</el-button>
      </li>
    </ol>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { addProjectFeedback, listProjectFeedback, resolveProjectFeedback, type MapProject, type ProjectFeedback } from '../api'
import { projectTime } from '../utils/projectWorkflow'

const props = defineProps<{ project: MapProject }>()
const emit = defineEmits<{ close: []; updated: [project: MapProject] }>()
const items = ref<ProjectFeedback[]>([])
const orderedItems = computed(() => [...items.value].reverse())
const content = ref('')
const loading = ref(false)
const loadFailed = ref(false)
const adding = ref(false)
const resolving = ref('')
const saving = computed(() => adding.value || !!resolving.value)
const error = ref('')
let active = true

function apply(result: { project: MapProject; items: ProjectFeedback[] }) {
  if (!active) return
  items.value = result.items
  emit('updated', result.project)
}

async function load() {
  loading.value = true
  error.value = ''
  loadFailed.value = false
  try {
    apply(await listProjectFeedback(props.project.id))
  } catch (failure) {
    loadFailed.value = true
    error.value = failure instanceof Error ? failure.message : 'Failed to load feedback'
  } finally {
    loading.value = false
  }
}

async function submit() {
  const text = content.value.trim()
  if (!text || loading.value || saving.value) return
  adding.value = true
  error.value = ''
  try {
    apply(await addProjectFeedback(props.project.id, text))
    loadFailed.value = false
    content.value = ''
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Failed to submit feedback'
  } finally {
    adding.value = false
  }
}

async function resolve(id: string) {
  if (saving.value) return
  resolving.value = id
  error.value = ''
  try {
    apply(await resolveProjectFeedback(props.project.id, id))
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : 'Failed to update feedback'
  } finally {
    resolving.value = ''
  }
}

onMounted(load)
onBeforeUnmount(() => { active = false })
</script>

<style scoped>
.feedback-form { display: grid; gap: 8px; margin-bottom: 18px; }
.feedback-form button { justify-self: start; }
textarea {
  min-height: 65px;
  resize: vertical;
  padding: 8px;
  border: 1px solid var(--workspace-border);
  border-radius: 4px;
  color: inherit;
  font: inherit;
}
.feedback-list { display: grid; gap: 8px; list-style: none; }
.feedback-list li { display: grid; gap: 6px; padding: 10px; border: 1px solid var(--workspace-border); border-radius: 5px; }
.feedback-list li > p { white-space: pre-wrap; overflow-wrap: anywhere; }
.feedback-list button { justify-self: start; }
.feedback-meta { display: flex; gap: 10px; color: var(--workspace-muted); font-size: 12px; }
.feedback-empty { color: var(--workspace-muted); }
.feedback-error { color: #a6312d; margin-block: 8px; }
</style>
