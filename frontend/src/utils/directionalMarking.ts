import type { DirectionalMarkingInput, MapPosition, MarkingDirection } from '../api'

export const MARKING_DIRECTIONS: Record<MarkingDirection, string> = {
  straight: 'Straight',
  left: 'Left Turn',
  right: 'Right Turn',
  straight_left: 'Straight + Left',
  straight_right: 'Straight + Right',
}

export function markingCorners(marking: DirectionalMarkingInput): MapPosition[] | null {
  const { center: [x, y, z], heading_deg: heading, length, width } = marking
  if (![x, y, z, heading, length, width].every(Number.isFinite) || length <= 0 || width <= 0) return null
  const angle = heading * Math.PI / 180
  const sin = Math.sin(angle)
  const cos = Math.cos(angle)
  return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([along, across]) => [
    x + along * length / 2 * sin + across * width / 2 * cos,
    y + along * length / 2 * cos - across * width / 2 * sin,
    z,
  ])
}

type Vertices = [number, number][]
const shaft: Vertices = [[0.42, 0.07], [0.58, 0.07], [0.58, 0.67], [0.42, 0.67]]
const straight: Vertices = [[0.26, 0.64], [0.50, 0.93], [0.74, 0.64]]
const right: Vertices = [[0.42, 0.58], [0.70, 0.58], [0.70, 0.72], [0.95, 0.52], [0.70, 0.32], [0.70, 0.46], [0.42, 0.46]]

export function createMarkingMesh(
  THREE: any, corners: MapPosition[], direction: MarkingDirection, onTop: boolean, preview: boolean,
) {
  const group = new THREE.Group()
  const floor = (u: number, v: number) => new THREE.Vector3(...([0, 1, 2] as const).map(axis => (
    (1 - u) * ((1 - v) * corners[0][axis] + v * corners[1][axis])
    + u * ((1 - v) * corners[3][axis] + v * corners[2][axis])
    + (axis === 2 ? 0.025 : 0)
  )))
  const mesh = (vertices: Vertices, color: number, opacity: number) => {
    const triangles = THREE.ShapeUtils.triangulateShape(vertices.map(([u, v]) => new THREE.Vector2(u, v)), [])
    const values = triangles.flatMap((triangle: number[]) => triangle.flatMap(index => floor(...vertices[index]).toArray()))
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(values, 3))
    const part = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({
      color, opacity, transparent: opacity < 1, depthWrite: false, depthTest: !onTop, side: THREE.DoubleSide,
    }))
    part.renderOrder = 1001
    group.add(part)
    return part
  }
  const hit = mesh([[0, 0], [0, 1], [1, 1], [1, 0]], 0xffffff, 0)
  const combination = direction.startsWith('straight')
  mesh(combination ? shaft : shaft.map(([u, v]) => [u, 0.07 + (v - 0.07) * 0.83]), 0xf5f3e8, 1)
  if (combination) mesh(straight, 0xf5f3e8, 1)
  if (direction.endsWith('right')) mesh(right, 0xf5f3e8, 1)
  if (direction.endsWith('left')) mesh(right.map(([u, v]) => [1 - u, v]), 0xf5f3e8, 1)
  const outline = new THREE.LineLoop(
    new THREE.BufferGeometry().setFromPoints([floor(0, 0), floor(0, 1), floor(1, 1), floor(1, 0)]),
    new THREE.LineBasicMaterial({ color: preview ? 0x55d8df : 0xffbc59, depthTest: !onTop, depthWrite: false }),
  )
  outline.visible = preview
  outline.renderOrder = 1002
  group.add(outline)
  return { group, hit, outline }
}
