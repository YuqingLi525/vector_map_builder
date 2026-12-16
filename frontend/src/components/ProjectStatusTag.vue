<template>
  <span class="project-status" :class="status">{{ PROJECT_STATUS_LABELS[status] }}</span>
</template>

<script setup lang="ts">
import type { ProjectStatus } from '../api'
import { PROJECT_STATUS_LABELS } from '../utils/projectWorkflow'

defineProps<{ status: ProjectStatus }>()
</script>

<style scoped>
.project-status {
  display: inline-block;
  width: max-content;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  color: #174e9d;
  background: #e8f1ff;
}
.completed { color: #166343; background: #e4f5ec; }
.needs_changes { color: #8b5103; background: #fff0d9; }
</style>
