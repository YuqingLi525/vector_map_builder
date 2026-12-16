<template>
  <div class="app-container">
    <main class="app-main">
      <ProjectHome v-if="!projectId" />
      <MapView v-else-if="project?.pointcloud && project.pointcloud_ready" ref="mapView" :initial-pointcloud="project.pointcloud">
        <template #project>
          <ProjectWorkspaceControls :project="project" :return-url="returnUrl" :can-leave="canLeave"
            @updated="updateProjectDetails" />
        </template>
        <template #status>
          <span class="status" :class="{ ok: health?.status === 'ok' }">
            {{ health ? (health.status === 'ok' ? 'Online' : 'Degraded') : 'Connecting...' }}
          </span>
          <span v-if="health" class="ll-status">
            Lanelet2 {{ health.lanelet2_available ? 'Ready' : 'Unavailable' }}
          </span>
        </template>
      </MapView>
      <div v-else class="open-project-message">
        <p :role="projectError ? 'alert' : 'status'">{{ projectError || 'Opening project...' }}</p>
        <a v-if="projectError" :href="returnUrl">Back to Projects</a>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import MapView from './views/MapView.vue'
import ProjectHome from './views/ProjectHome.vue'
import ProjectWorkspaceControls from './components/ProjectWorkspaceControls.vue'
import { getHealth, getProject, projectId, type HealthInfo, type MapProject } from './api'
import { projectListUrl, readProjectListState } from './utils/projectWorkflow'

const health = ref<HealthInfo | null>(null)
const mapView = ref<InstanceType<typeof MapView>>()
const project = ref<MapProject | null>(null)
const projectError = ref('')
const returnUrl = projectListUrl(readProjectListState(window.location.search))

async function canLeave() {
  return await mapView.value?.confirmProjectReturn() ?? false
}

function updateProjectDetails(details: MapProject) {
  if (project.value?.id !== details.id) return
  const { name, status, updated_at, pending_feedback_count } = details
  project.value = { ...project.value, name, status, updated_at, pending_feedback_count }
}

async function refreshHealth() {
  try {
    health.value = await getHealth()
  } catch {
    health.value = null
  }
}

onMounted(async () => {
  if (!projectId) return
  try {
    project.value = await getProject(projectId)
    if (!project.value.pointcloud) projectError.value = 'Please bind a point cloud from the project list first.'
    else if (!project.value.pointcloud_ready) projectError.value = `Point cloud "${project.value.pointcloud}" is not ready. Please restore its source files.`
    else await refreshHealth()
  } catch (error) {
    projectError.value = error instanceof Error ? error.message : 'Unable to open project'
  }
})
</script>

<style>
:root {
  --workspace-panel: #ffffff;
  --workspace-surface: #f7f9fc;
  --workspace-hover: #f0f4fa;
  --workspace-border: #dce3ec;
  --workspace-border-strong: #c2cddb;
  --workspace-muted: #536277;
  --workspace-accent: #175dc2;
  --workspace-active: #e8f1ff;
  --workspace-danger: #c43b36;
  --workspace-tool-size: 32px;
  --workspace-icon-size: 16px;
  --workspace-radius: 6px;
  --workspace-shadow: 0 2px 8px rgba(15, 30, 50, 0.08);
}

* {
  margin: 0;
  padding: 0;
  box-sizing: border-box;
}

html, body, #app {
  width: 100%;
  height: 100%;
  overflow: hidden;
}

.app-container {
  display: flex;
  flex-direction: column;
  height: 100dvh;
  font-family: Inter, "Noto Sans SC", "Microsoft YaHei", system-ui, sans-serif;
  color: #1d2c3e;
}

.open-project-message { padding: 24px; }
.open-project-message a { color: var(--workspace-accent); }

.status {
  padding: 2px 8px;
  border-radius: 4px;
  color: #805309;
  background: #fff4dd;
  font-size: 12px;
}

.status.ok {
  color: #176440;
  background: #e6f5ed;
}

.ll-status {
  font-size: 12px;
  opacity: 0.8;
}

.app-main {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
</style>
