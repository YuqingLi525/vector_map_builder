<template>
  <div class="workspace-project">
    <a class="project-link" :href="returnUrl" @click.prevent="goBack">
      <el-icon aria-hidden="true"><ArrowLeft /></el-icon>Projects
    </a>
    <el-dropdown trigger="click" placement="bottom-start" @command="runCommand">
      <button type="button" class="project-name" :title="project.name" :aria-label="`Project Actions · ${project.name}`">
        <span>{{ project.name }}</span> <el-icon aria-hidden="true"><ArrowDown /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item command="rename" :disabled="saving">Rename Project</el-dropdown-item>
          <el-dropdown-item command="complete" :disabled="saving || project.status === 'needs_changes'">
            {{ project.status === 'completed' ? 'Mark In Progress' : 'Mark Completed' }}
          </el-dropdown-item>
          <el-dropdown-item command="feedback" :disabled="saving">
            {{ project.status === 'needs_changes' ? `Review Feedback (${project.pending_feedback_count})` : 'Feedback' }}
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <ProjectStatusTag :status="project.status" />

    <el-dialog v-model="renameOpen" title="Rename Project" width="min(420px, 94vw)" append-to-body :close-on-click-modal="false"
      :close-on-press-escape="!saving" :show-close="!saving">
      <form class="rename-form" @submit.prevent="rename">
        <label for="workspace-project-name">Project Name</label>
        <el-input id="workspace-project-name" v-model.trim="name" maxlength="80" :disabled="saving" />
        <p v-if="renameError" role="alert">{{ renameError }}</p>
        <el-button size="small" native-type="submit" type="primary" :disabled="!name || name === project.name"
          :loading="saving">Save Name</el-button>
      </form>
    </el-dialog>
    <ProjectFeedbackDialog v-if="feedbackOpen" :project="project" @close="feedbackOpen = false"
      @updated="emit('updated', $event)" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ArrowDown, ArrowLeft } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { getProject, updateProject, type MapProject } from '../api'
import ProjectFeedbackDialog from './ProjectFeedbackDialog.vue'
import ProjectStatusTag from './ProjectStatusTag.vue'

const props = defineProps<{ project: MapProject; returnUrl: string; canLeave: () => Promise<boolean> }>()
const emit = defineEmits<{ updated: [project: MapProject] }>()
const name = ref('')
const renameOpen = ref(false)
const renameError = ref('')
const feedbackOpen = ref(false)
const saving = ref(false)
let leaving = false

async function goBack() {
  if (leaving) return
  leaving = true
  try {
    if (await props.canLeave()) window.location.assign(props.returnUrl)
  } finally {
    leaving = false
  }
}

function runCommand(command: 'rename' | 'complete' | 'feedback') {
  if (saving.value) return
  switch (command) {
    case 'rename':
      name.value = props.project.name
      renameError.value = ''
      renameOpen.value = true
      break
    case 'complete': void changeCompletion(); break
    case 'feedback': feedbackOpen.value = true; break
  }
}

async function rename() {
  if (!name.value || name.value === props.project.name || saving.value) return
  saving.value = true
  renameError.value = ''
  try {
    emit('updated', await updateProject(props.project.id, { name: name.value }))
    renameOpen.value = false
  } catch (error) {
    renameError.value = error instanceof Error ? error.message : 'Rename failed'
  } finally {
    saving.value = false
  }
}

async function changeCompletion() {
  if (props.project.status === 'needs_changes') return
  const status = props.project.status === 'completed' ? 'in_progress' : 'completed'
  saving.value = true
  try {
    emit('updated', await updateProject(props.project.id, { status }))
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : 'Failed to update project status')
    const latest = await getProject(props.project.id).catch(() => null)
    if (latest) emit('updated', latest)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.workspace-project { display: inline-flex; align-items: center; gap: 6px; margin-right: 7px; }
.project-link {
  display: inline-flex; align-items: center; gap: 3px; padding: 5px 4px; font-size: 12px;
  color: var(--workspace-accent); text-decoration: none; white-space: nowrap;
}
.project-link:hover { text-decoration: underline; }
.project-name {
  display: flex; align-items: center; gap: 4px; max-width: 195px; padding: 4px 6px;
  border: 1px solid transparent; border-radius: 4px; background: var(--workspace-panel);
  color: #1d2c3e; font: inherit; font-size: 12px; cursor: pointer;
}
.project-name span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.project-name:hover, .project-name[aria-expanded='true'] {
  border-color: var(--workspace-border); background: var(--workspace-active); color: var(--workspace-accent);
}
.project-link:focus-visible, .project-name:focus-visible { outline: 2px solid var(--workspace-accent); outline-offset: 1px; }
.rename-form { display: grid; gap: 9px; }
.rename-form button { justify-self: start; }
.rename-form [role='alert'] { color: #a6312d; }
</style>
