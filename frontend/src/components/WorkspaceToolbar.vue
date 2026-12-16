<template>
  <header class="workspace-toolbar">
    <nav class="menu-bar" aria-label="Main Menu">
      <h1>Vector Map Builder</h1>
      <slot name="project" />
      <el-dropdown v-for="menu in menus" :key="menu.name" trigger="click" placement="bottom-start"
        @command="emit('command', $event)">
        <button type="button" class="menu-trigger">{{ menu.name }} <span aria-hidden="true">▾</span></button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item v-for="item in menu.items" :key="item.id"
              :command="item.id" :disabled="item.disabled" :divided="item.divided">
              {{ item.label }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <div class="toolbar-status"><slot name="status" /></div>
    </nav>
    <slot />
  </header>
</template>

<script setup lang="ts">
defineProps<{
  menus: { name: string; items: { id: string; label: string; disabled?: boolean; divided?: boolean }[] }[]
}>()
const emit = defineEmits<{ command: [command: string] }>()
</script>

<style scoped>
.workspace-toolbar { min-width: 0; background: var(--workspace-panel); }
.menu-bar {
  display: flex;
  align-items: center;
  gap: 3px;
  padding: 4px 12px;
  min-height: 39px;
  overflow-x: auto;
  border-bottom: 1px solid var(--workspace-border);
  scrollbar-width: thin;
}
.menu-bar > * { flex-shrink: 0; }
h1 { margin: 0 14px 0 0; font-size: 14px; font-weight: 650; letter-spacing: .015em; }
.menu-trigger {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  border: 1px solid transparent;
  border-radius: var(--workspace-radius, 6px);
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.menu-trigger:hover, .menu-trigger[aria-expanded='true'] {
  background: var(--workspace-active);
  border-color: var(--workspace-border);
  color: var(--workspace-accent);
}
.menu-trigger:focus-visible { outline: 2px solid var(--workspace-accent); outline-offset: -2px; }
.menu-trigger span { color: var(--workspace-muted); }
.toolbar-status { margin-left: auto; padding-left: 12px; }
</style>
