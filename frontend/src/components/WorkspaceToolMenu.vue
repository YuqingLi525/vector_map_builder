<template>
  <el-popover v-model:visible="open" role="dialog" trigger="click" placement="bottom-start" :width="width" :persistent="false"
    @after-enter="focusContent">
    <template #reference>
      <button ref="trigger" type="button" class="tool-trigger" :aria-label="ariaLabel || label"
        :title="label" :aria-expanded="open" @keydown.esc.stop="close">
        <el-icon v-if="$slots.icon" aria-hidden="true"><slot name="icon" /></el-icon>
        {{ label }} <span aria-hidden="true">▾</span>
      </button>
    </template>
    <div ref="content" class="tool-content" role="group" :aria-label="ariaLabel || label" @keydown.esc.stop="close">
      <slot :close="close" />
    </div>
  </el-popover>
</template>

<script setup lang="ts">
import { ref } from 'vue'

withDefaults(defineProps<{ label: string; ariaLabel?: string; width?: number }>(), { width: 220 })
const open = defineModel<boolean>('open', { required: true })
const trigger = ref<HTMLButtonElement>()
const content = ref<HTMLDivElement>()

function focusContent() {
  if (open.value) content.value?.querySelector<HTMLElement>('button:enabled, input:enabled, select:enabled')?.focus()
}

function close() {
  open.value = false
  trigger.value?.focus()
}
</script>

<style scoped>
.tool-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  justify-content: center;
  height: var(--workspace-tool-size);
  padding: 0 10px;
  border: 1px solid var(--workspace-border);
  border-radius: var(--workspace-radius, 6px);
  background: var(--workspace-panel);
  color: inherit;
  font: inherit;
  font-size: 12px;
  font-weight: 550;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}
.tool-trigger:hover, .tool-trigger[aria-expanded='true'] {
  border-color: var(--workspace-accent);
  color: var(--workspace-accent);
  background: var(--workspace-active);
}
.tool-trigger:focus-visible { outline: 2px solid var(--workspace-accent); outline-offset: -2px; }
.tool-trigger span { margin-left: 2px; color: var(--workspace-muted); }
.tool-trigger .el-icon { font-size: var(--workspace-icon-size); }
.tool-content { display: grid; gap: 7px; max-height: 65dvh; overflow-y: auto; }
</style>
