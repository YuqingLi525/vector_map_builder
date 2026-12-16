<template>
  <svg class="drawing-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="paths[name]" />
  </svg>
</template>

<script setup lang="ts">
defineProps<{ name: keyof typeof paths }>()

const paths = {
  select: 'M5 3l13 10-6 1-3 6z',
  polyline: 'M5 16l6-8 8 6M3 16a2 2 0 1 0 4 0 2 2 0 1 0-4 0m6-8a2 2 0 1 0 4 0 2 2 0 1 0-4 0m8 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
  curve: 'M6 16C10 16 13 6 18 6M3 16a2 2 0 1 0 4 0 2 2 0 1 0-4 0M17 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
  polygon: 'M5 5l10-2 6 8-5 9-10-2-3-7z',
}
</script>

<style scoped>
.drawing-icon { width: 18px; height: 18px; }
</style>
