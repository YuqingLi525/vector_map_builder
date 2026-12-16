import { computed, ref, shallowRef, type Ref } from 'vue'
import type { MapPosition } from '../api'
import type { DrawingManager, MousePos } from './DrawingManager'
import { closePolygon, horizontalDistances } from './drawingGeometry'

export function useWorkspaceSketch(manager: Ref<DrawingManager | null>) {
  const mode = ref<'measure' | 'polygon' | null>(null)
  const points = shallowRef<MapPosition[]>([])
  const ring = shallowRef<MapPosition[]>([])
  const error = ref('')
  const distances = computed(() => horizontalDistances(points.value))
  const totalDistance = computed(() => distances.value.reduce((total, value) => total + value, 0))

  function pick({ x, y, z }: MousePos) {
    if (!mode.value) return
    points.value = [...points.value, [x, y, z]]
    error.value = ''
    render()
    manager.value?.startPicking(true)
  }

  function render() {
    manager.value?.showWorkspaceSketch(ring.value.length ? ring.value : points.value, mode.value === 'measure')
  }

  function resume() {
    const drawing = manager.value
    if (!drawing || !mode.value) return
    ring.value = []
    error.value = ''
    render()
    drawing.onPointPicked = pick
    drawing.startPicking(true)
  }

  function detach() {
    const drawing = manager.value
    if (drawing?.onPointPicked !== pick) return
    drawing.stopPicking()
    drawing.onPointPicked = undefined
  }

  function exit() {
    if (!mode.value) return
    detach()
    mode.value = null
    points.value = []
    ring.value = []
    error.value = ''
    render()
  }

  function start(next: 'measure' | 'polygon') {
    exit()
    mode.value = next
    resume()
  }

  function undo() {
    if (!mode.value || !points.value.length) return
    points.value = points.value.slice(0, -1)
    if (ring.value.length) resume()
    else {
      error.value = ''
      render()
    }
  }

  function complete() {
    if (mode.value !== 'polygon' || ring.value.length) return
    try {
      ring.value = closePolygon(points.value)
      error.value = ''
      detach()
      render()
    } catch (failure) {
      error.value = failure instanceof Error ? failure.message : '外环无效'
    }
  }

  function clearMeasurements() {
    if (mode.value !== 'measure') return
    points.value = []
    render()
  }

  return { mode, points, ring, error, distances, totalDistance, start, exit, undo, complete, resume, clearMeasurements }
}
