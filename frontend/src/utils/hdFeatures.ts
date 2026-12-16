import type { MapPosition } from '../api'

export const FEATURE_LABELS = {
  road_group: 'Road Group',
  junction: 'Junction',
  crosswalk: 'Crosswalk',
  traffic_sign: 'Traffic Sign',
  obstacle: 'Obstacle',
  pole: 'Pole',
  parking: 'Parking Area',
  no_parking: 'No-Parking Area',
  speed_limit: 'Speed Limit',
  signal_control: 'Signal Control',
} as const
export type FeatureKind = keyof typeof FEATURE_LABELS
export interface FeatureRecord {
  id: number
  kind: FeatureKind
  name: string
  attrs: Record<string, string>
  lanelet_ids?: number[]
  road_group_id?: number | null
  boundary_ids?: number[]
  reference_boundary_id?: number | null
  driving_side?: 'left' | 'right'
  ring?: MapPosition[]
  position?: MapPosition
  connections?: { incoming_id: number; connecting_id: number; outgoing_id: number; allowed: boolean }[]
  rule_id?: number | null
  signal_id?: number
  stop_line_id?: number | null
  crosswalk_id?: number | null
  scope?: 'road_group' | 'lanelet'
  target_id?: number
  value?: number
  unit?: 'km/h' | 'm/s' | 'mph'
  direction?: 'forward' | 'backward' | 'both'
  start?: number
  end?: number | null
  display_paths?: MapPosition[][]
}
export type FeatureInput = Omit<FeatureRecord, 'id' | 'display_paths'>

export const AREA_KINDS = new Set<FeatureKind>(['junction', 'crosswalk', 'parking', 'no_parking'])
export const POINT_KINDS = new Set<FeatureKind>(['traffic_sign', 'obstacle', 'pole'])
const AREA_COLORS: Partial<Record<FeatureKind, number>> = { junction: 0x7f9cf5, crosswalk: 0xe9e6d5, parking: 0x47a7e3, no_parking: 0xed6464 }
const POINT_COLORS: Partial<Record<FeatureKind, number>> = { traffic_sign: 0xf7d264, obstacle: 0xed6464, pole: 0x65dae2 }

export function createFeatureMesh(THREE: any, feature: FeatureRecord, onTop: boolean) {
  const group = new THREE.Group()
  let hit
  const color = AREA_COLORS[feature.kind] ?? POINT_COLORS[feature.kind] ??
    (feature.kind === 'speed_limit' ? 0xf9a04a : feature.kind === 'road_group' ? 0x8ccde5 : 0xef9a9a)
  const material = new THREE.MeshBasicMaterial({ color, depthTest: !onTop, depthWrite: false, side: THREE.DoubleSide })
  if (feature.ring) {
    const points = feature.ring.slice(0, -1)
    const polygon = points.map(([x, y]) => new THREE.Vector2(x, y))
    const vertices = THREE.ShapeUtils.triangulateShape(polygon, []).flatMap((triangle: number[]) =>
      triangle.flatMap(index => points[index]))
    const area = new THREE.BufferGeometry()
    area.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3))
    material.transparent = true
    material.opacity = 0.24
    hit = new THREE.Mesh(area, material)
    group.add(new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints(points.map(point => new THREE.Vector3(...point))),
      new THREE.LineBasicMaterial({ color, depthTest: !onTop, depthWrite: false }),
    ))
  } else if (feature.position) {
    hit = new THREE.Mesh(new THREE.SphereGeometry(0.22, 10, 8), material)
    hit.position.set(...feature.position)
    hit.position.z += 0.24
  } else if (feature.display_paths?.length) {
    material.dispose()
    const positions = feature.display_paths.flatMap(path => path.slice(1).flatMap((point, index) =>
      [path[index], point].flatMap(([x, y, z]) => [x, y, z + 0.04])))
    const segments = new THREE.BufferGeometry()
    segments.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
    hit = new THREE.LineSegments(segments, new THREE.LineBasicMaterial({
      color, depthTest: !onTop, depthWrite: false, transparent: true, opacity: 0.7,
    }))
  } else {
    material.dispose()
    return null
  }
  group.add(hit)
  for (const child of group.children) child.renderOrder = 1000
  return { group, hit, color }
}
