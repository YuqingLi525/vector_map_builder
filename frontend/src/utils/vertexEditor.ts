import { computed, ref, shallowRef, type Ref } from 'vue'
import { getBoundaryVertex, moveBoundaryVertex, type BoundaryVertex, type MapPosition, type VertexMove } from '../api'
import type { AnnotationDetail } from './annotationDetail'
import type { DrawingManager, EditableVertex } from './DrawingManager'

const samePosition = (a: MapPosition, b: MapPosition) => a.every((value, index) => value === b[index])

export function useVertexEditor(
  manager: Ref<DrawingManager | null>,
  onCommit: (result: VertexMove) => Promise<void>,
) {
  const editing = ref(false)
  const saving = ref(false)
  const draft = ref<(number | null)[]>([])
  const selected = shallowRef<EditableVertex | null>(null)
  const references = shallowRef<BoundaryVertex | null>(null)
  const error = ref('')
  let revision: number | undefined
  let paths: AnnotationDetail['paths'] = []
  let vertices: EditableVertex[] = []
  let selectionSequence = 0

  const position = computed<MapPosition | null>(() => draft.value.length === 3 && draft.value.every(Number.isFinite)
    ? draft.value as MapPosition : null)
  const changed = computed(() => !!selected.value &&
    (!position.value || !samePosition(position.value, selected.value.position)))

  function render() {
    const vertex = selected.value
    const next = position.value
    const activeVertices = vertices.map(item => item.pointId === vertex?.pointId && next
      ? { ...item, position: next } : item)
    manager.value?.updateEditableVertices(activeVertices)
    const preview = vertex && next ? paths.flatMap(path => {
      if (!path.pointIds?.includes(vertex.pointId)) return []
      return [path.coords.map((coord, index) => path.pointIds?.[Math.floor(index / 3)] === vertex.pointId
        ? next[index % 3] : coord)]
    }) : []
    manager.value?.showVertexPreview(activeVertices.map(item => item.position), preview)
    manager.value?.showSelectedPoint(next ?? vertex?.position)
  }

  function setDraft(values: (number | null)[]) {
    if (!selected.value || saving.value) return
    draft.value = values
    render()
  }

  function choose(vertex: EditableVertex): boolean {
    if (!editing.value || saving.value) return false
    // Use the source position for the comparison and for rejecting stale requests.
    if (vertex.pointId === selected.value?.pointId) return true
    if (changed.value) {
      error.value = '请先提交或取消当前顶点的调整'
      return false
    }
    selected.value = vertex
    draft.value = [...vertex.position]
    error.value = ''
    references.value = null
    render()
    const sequence = ++selectionSequence
    void getBoundaryVertex(vertex.lineId, vertex.pointId).then(result => {
      if (sequence !== selectionSequence) return
      if (result.revision !== revision) {
        error.value = '地图版本已变化，请重新读取顶点'
        return
      }
      references.value = result
    }).catch(failure => {
      if (sequence === selectionSequence) error.value = failure instanceof Error ? failure.message : '读取顶点失败'
    })
    return true
  }

  function start(detail: AnnotationDetail) {
    if (!manager.value || detail.revision === undefined) return
    revision = detail.revision
    paths = detail.paths.filter(path => path.lineId !== undefined && path.pointIds?.length)
    vertices = paths.flatMap(path => path.pointIds!.map((pointId, index) => {
      const offset = index * 3
      return { lineId: path.lineId!, pointId,
        position: [path.coords[offset], path.coords[offset + 1], path.coords[offset + 2]] }
    }))
    if (!vertices.length) return
    editing.value = true
    manager.value.setVertexEditing({ vertices, select: choose, move: setDraft })
    render()
  }

  function cancel() {
    selectionSequence++
    editing.value = false
    selected.value = null
    references.value = null
    draft.value = []
    error.value = ''
    paths = []
    vertices = []
    revision = undefined
    manager.value?.setVertexEditing(null)
  }

  async function confirm() {
    const vertex = selected.value
    const next = position.value
    const editor = manager.value
    const current = references.value
    if (!vertex || !editor || !current || !next || !changed.value || saving.value) return
    saving.value = true
    error.value = ''
    try {
      const result = await moveBoundaryVertex(vertex.lineId, vertex.pointId, current.revision, next)
      cancel()
      await onCommit(result)
      const restore = async (expected: MapPosition, coords: MapPosition) => {
        const live = await getBoundaryVertex(vertex.lineId, vertex.pointId)
        if (!samePosition(live.coords, expected)
          || live.line_ids.join() !== result.line_ids.join() || live.lanelet_ids.join() !== result.lanelet_ids.join()) {
          throw new Error('顶点或引用已变化，请重新读取')
        }
        await onCommit(await moveBoundaryVertex(vertex.lineId, vertex.pointId, live.revision, coords))
      }
      editor.pushHistory({
        type: 'move_vertex', description: '移动顶点',
        undo: () => restore(result.coords, result.original),
        redo: () => restore(result.original, result.coords),
      })
    } catch (failure) {
      error.value = failure instanceof Error ? failure.message : '移动顶点失败'
    } finally {
      saving.value = false
    }
  }

  return { editing, saving, selected, draft, changed, position, references, error, choose, start, cancel, setDraft, confirm }
}
