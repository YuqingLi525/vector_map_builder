<template>
  <div class="projects">
    <header class="project-header"><strong>Vector Map Builder</strong></header>
    <div class="project-layout">
      <nav class="project-navigation" aria-label="Map Projects">
        <button v-for="view in PROJECT_VIEWS" :key="view.id" type="button"
          :aria-current="state.view === view.id ? 'page' : undefined" @click="switchView(view.id)">
          <el-icon aria-hidden="true"><component :is="viewIcons[view.id]" /></el-icon>
          {{ view.label }}
        </button>
      </nav>

      <section v-if="state.view === 'upload'" class="project-content" aria-labelledby="upload-heading">
        <h1 id="upload-heading">New / Upload Project</h1>
        <div class="upload-layout">
          <form class="new-project" @submit.prevent="submit">
            <label>Project Name<input v-model.trim="name" required maxlength="80" autocomplete="off" placeholder="Enter project name"></label>
            <label>Point Cloud
              <select v-model="cloud" required>
                <option disabled value="">Select ready point cloud</option>
                <option v-for="item in clouds" :key="item.name" :value="item.name">{{ item.name }}</option>
              </select>
            </label>
            <label>Vector Map
              <select v-model="source">
                <option value="">Blank Vector Map</option>
                <option v-for="project in savedProjects" :key="project.id" :value="project.id">Copy {{ project.name }}</option>
              </select>
            </label>
            <p v-if="createError" role="alert">{{ createError }}</p>
            <el-button native-type="submit" type="primary" :disabled="!name || !cloud" :loading="creating">Create &amp; Open Editor</el-button>
          </form>
          <section class="cloud-upload" aria-labelledby="pcd-upload-heading">
            <h2 id="pcd-upload-heading">Import Point Cloud</h2>
            <FileManager mode="cloud" @ready="refresh" />
          </section>
        </div>
        <p v-if="loadError" role="alert">{{ loadError }} <el-button link @click="refresh">Reload</el-button></p>
      </section>

      <section v-else class="project-content project-list" aria-labelledby="project-heading" :aria-busy="loading">
        <h1 id="project-heading">{{ viewLabel }}</h1>
        <div class="project-filters">
          <label>Project Name<input v-model="state.keyword" placeholder="Search projects..." maxlength="80" type="search"></label>
          <label>Status
            <select v-model="state.status">
              <option value="">All Statuses</option>
              <option v-for="status in availableStatuses" :key="status" :value="status">{{ PROJECT_STATUS_LABELS[status] }}</option>
            </select>
          </label>
          <label>Sort By
            <select v-model="state.order">
              <option value="newest">Newest First</option>
              <option value="oldest">Oldest First</option>
            </select>
          </label>
          <el-button :loading="loading" @click="refresh">Refresh</el-button>
        </div>
        <p v-if="loadError" role="alert">{{ loadError }} <el-button link @click="refresh">Reload</el-button></p>
        <p v-else-if="loading && !projects.length" role="status">Loading projects…</p>
        <p v-else-if="!visibleProjects.length" class="empty-projects">No matching projects found.</p>
        <div v-else class="project-table">
          <table>
            <thead><tr><th scope="col">Project</th><th scope="col">Status</th><th scope="col">Last Updated</th><th scope="col">Actions</th></tr></thead>
            <tbody>
              <tr v-for="project in visibleProjects" :key="project.id">
                <td class="project-identity">
                  <a v-if="project.pointcloud_ready" class="project-title" :href="projectListUrl(state, project.id)">{{ project.name }}</a>
                  <strong v-else class="project-title">{{ project.name }}</strong>
                  <span v-if="project.pointcloud_ready" class="project-detail">{{ project.pointcloud }} · {{ project.has_vectors ? 'Vector map saved' : 'Blank vector map' }}</span>
                  <p v-else-if="project.pointcloud" class="project-warning">Point cloud "{{ project.pointcloud }}" is not ready. Please restore source files.</p>
                  <form v-else class="bind-default" @submit.prevent="bindLegacy">
                    <label>Bind Point Cloud to Legacy Map
                      <select v-model="legacyCloud" required>
                        <option value="" disabled>Select ready point cloud</option>
                        <option v-for="item in clouds" :key="item.name" :value="item.name">{{ item.name }}</option>
                      </select>
                    </label>
                    <el-button size="small" type="primary" native-type="submit" :disabled="!legacyCloud" :loading="binding">Bind Cloud</el-button>
                    <p v-if="bindError" role="alert">{{ bindError }}</p>
                  </form>
                </td>
                <td><ProjectStatusTag :status="project.status" /></td>
                <td class="project-time">
                  <time v-if="project.updated_at" :datetime="project.updated_at">{{ projectTime(project.updated_at) }}</time>
                  <span v-else>Unknown</span>
                </td>
                <td class="project-actions">
                  <el-button v-if="project.pointcloud_ready" size="small" type="primary" plain tag="a" :href="projectListUrl(state, project.id)">
                    Open
                  </el-button>
                  <el-button size="small" :aria-label="`Feedback for ${project.name}`"
                    @click="feedbackProjectId = project.id">
                    Feedback{{ project.pending_feedback_count ? ` (${project.pending_feedback_count})` : '' }}
                  </el-button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
    <ProjectFeedbackDialog v-if="feedbackProject" :key="feedbackProject.id" :project="feedbackProject"
      @close="feedbackProjectId = ''" @updated="applyProject" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { CircleCheck, Grid, Stopwatch, Upload } from '@element-plus/icons-vue'
import { bindDefaultPointcloud, createProject, listPointclouds, listProjects, type MapProject, type PointCloudItem } from '../api'
import FileManager from '../components/FileManager.vue'
import ProjectFeedbackDialog from '../components/ProjectFeedbackDialog.vue'
import ProjectStatusTag from '../components/ProjectStatusTag.vue'
import {
  filterProjects, PROJECT_STATUS_LABELS, PROJECT_VIEWS, projectListUrl, projectStatuses, projectTime, readProjectListState,
} from '../utils/projectWorkflow'

const viewIcons = { all: Grid, completed: CircleCheck, active: Stopwatch, upload: Upload }
const state = reactive(readProjectListState(window.location.search))
const viewLabel = computed(() => PROJECT_VIEWS.find(view => view.id === state.view)?.label)
const availableStatuses = computed(() => projectStatuses(state.view))
const projects = ref<MapProject[]>([])
const visibleProjects = computed(() => filterProjects(projects.value, state))
const clouds = ref<PointCloudItem[]>([])
const savedProjects = computed(() => projects.value.filter(project => project.has_vectors))
const name = ref('')
const cloud = ref('')
const source = ref('')
const loading = ref(true)
const creating = ref(false)
const loadError = ref('')
const createError = ref('')
const legacyCloud = ref('')
const binding = ref(false)
const bindError = ref('')
const feedbackProjectId = ref('')
const feedbackProject = computed(() => projects.value.find(project => project.id === feedbackProjectId.value))
let refreshVersion = 0

function switchView(view: typeof state.view) {
  state.view = view
  if (state.status && !projectStatuses(view).includes(state.status)) state.status = ''
}

watch(state, () => window.history.replaceState(null, '', projectListUrl(state)))

function applyProject(project: MapProject) {
  projects.value = projects.value.map(item => item.id === project.id ? project : item)
}

async function refresh() {
  const version = ++refreshVersion
  loading.value = true
  loadError.value = ''
  try {
    const [currentProjects, readyClouds] = await Promise.all([listProjects(), listPointclouds()])
    if (version !== refreshVersion) return
    projects.value = currentProjects
    clouds.value = readyClouds
  } catch (error) {
    if (version === refreshVersion) loadError.value = error instanceof Error ? error.message : 'Failed to load projects'
  } finally {
    if (version === refreshVersion) loading.value = false
  }
}

async function submit() {
  if (creating.value || !name.value || !cloud.value) return
  creating.value = true
  createError.value = ''
  try {
    const project = await createProject(name.value, cloud.value, source.value || null)
    const returnState = state.view === 'upload' ? readProjectListState() : state
    window.location.assign(projectListUrl(returnState, project.id))
  } catch (error) {
    createError.value = error instanceof Error ? error.message : 'Failed to create project'
  } finally {
    creating.value = false
  }
}

async function bindLegacy() {
  if (binding.value || !legacyCloud.value) return
  binding.value = true
  bindError.value = ''
  try {
    applyProject(await bindDefaultPointcloud(legacyCloud.value))
  } catch (error) {
    bindError.value = error instanceof Error ? error.message : 'Failed to bind point cloud'
  } finally {
    binding.value = false
  }
}

onMounted(refresh)
</script>

<style scoped>
.projects { height: 100%; overflow: auto; background: #f4f7fb; }
.project-header { padding: 16px 24px; background: var(--workspace-panel); border-bottom: 1px solid var(--workspace-border); }
.project-layout { min-height: calc(100% - 53px); display: grid; grid-template-columns: 183px minmax(0, 1fr); }
.project-navigation { display: flex; flex-direction: column; gap: 5px; padding: 24px 12px; background: var(--workspace-panel); border-right: 1px solid var(--workspace-border); }
.project-navigation button {
  display: flex; align-items: center; gap: 9px; padding: 9px 12px;
  border: 1px solid transparent; border-radius: 5px; background: transparent;
  color: var(--workspace-muted); cursor: pointer; font: inherit; font-size: 13px; text-align: left;
}
.project-navigation .el-icon { font-size: var(--workspace-icon-size); }
.project-navigation button:hover, .project-navigation button[aria-current='page'] {
  color: var(--workspace-accent); background: var(--workspace-active);
}
.project-navigation button[aria-current='page'] { border-color: #c3d8f5; font-weight: 650; }
.project-content { width: 100%; max-width: 1260px; margin-inline: auto; padding: 28px clamp(16px, 4vw, 46px); }
h1 { margin-bottom: 19px; font-size: 24px; }
h2 { margin-bottom: 12px; font-size: 16px; }
.project-filters { display: flex; gap: 12px; align-items: end; flex-wrap: wrap; margin-bottom: 14px; }
.project-filters label { min-width: 126px; }
.project-filters label:first-child { flex: 1; max-width: 320px; min-width: 165px; }
label { display: grid; gap: 5px; color: var(--workspace-muted); font-size: 13px; }
input, select {
  width: 100%; min-width: 0; min-height: 32px; padding: 5px 8px; border: 1px solid var(--workspace-border);
  border-radius: 4px; background: var(--workspace-panel); color: #1d2c3e; font: inherit;
}
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible {
  outline: 2px solid var(--workspace-accent); outline-offset: 2px;
}
.project-table { overflow-x: auto; border: 1px solid var(--workspace-border); border-radius: 7px; background: var(--workspace-panel); }
table { width: 100%; min-width: 520px; border-collapse: collapse; font-size: 13px; text-align: left; }
th, td { padding: 11px 14px; border-bottom: 1px solid var(--workspace-border); vertical-align: middle; }
th { color: var(--workspace-muted); background: #f9fbfe; white-space: nowrap; }
tr:last-child td { border-bottom: 0; }
.project-identity { width: 58%; overflow-wrap: anywhere; }
.project-title { display: block; margin-bottom: 3px; color: inherit; font-size: 14px; font-weight: 650; }
a.project-title { width: fit-content; color: var(--workspace-accent); text-decoration: none; }
a.project-title:hover { text-decoration: underline; }
.project-detail, .project-time { color: var(--workspace-muted); }
.project-time, .project-actions { white-space: nowrap; }
.project-actions { display: flex; align-items: center; gap: 6px; }
.project-actions a.el-button { text-decoration: none; }
.project-warning, [role='alert'] { color: #a6312d; font-size: 13px; }
.bind-default { display: flex; flex-wrap: wrap; gap: 7px; align-items: end; padding-top: 5px; }
.bind-default label { max-width: 100%; }
.upload-layout { display: grid; gap: 14px; grid-template-columns: minmax(250px, 1fr) minmax(240px, 1fr); align-items: start; }
.new-project, .cloud-upload, .empty-projects {
  padding: 17px; border: 1px solid var(--workspace-border); border-radius: 7px; background: var(--workspace-panel);
}
.new-project { display: grid; gap: 15px; }
.new-project button { justify-self: start; }
.empty-projects { color: var(--workspace-muted); }
@media (max-width: 850px) { .upload-layout { grid-template-columns: 1fr; } }
@media (max-width: 680px) {
  .project-layout { grid-template-columns: 1fr; align-content: start; }
  .project-navigation { flex-direction: row; flex-wrap: wrap; padding: 8px; border-right: 0; border-bottom: 1px solid var(--workspace-border); }
  .project-content { padding-block: 20px; }
}
</style>
