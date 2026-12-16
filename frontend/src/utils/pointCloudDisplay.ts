import type { PointCloudAttributes } from '../api'

export type CloudColor = 'height' | 'intensity' | 'original'
export type IntensityRange = [number, number]
export type GroundFilter = 'all' | 'ground' | 'nonGround'
export interface GroundLabels {
  ground: Set<number>
  nonGround: Set<number>
}

export function parseGroundLabels(ground: string, nonGround: string): GroundLabels | null {
  const parse = (text: string) => {
    const tokens = text.trim().split(/[\s,，]+/)
    if (tokens.some(token => !/^[+-]?\d+$/.test(token))) return null
    const values = tokens.map(Number)
    if (values.some(value => !Number.isSafeInteger(value))) return null
    return new Set(values)
  }
  const groundValues = parse(ground)
  const otherValues = parse(nonGround)
  if (!groundValues || !otherValues || [...groundValues].some(value => otherValues.has(value))) return null
  return { ground: groundValues, nonGround: otherValues }
}

export function groundClassifications(filter: GroundFilter) {
  return {
    0: { name: '未知', visible: filter === 'all', color: [1, 1, 1, 1] },
    1: { name: '地面', visible: filter !== 'nonGround', color: [1, 1, 1, 1] },
    2: { name: '非地面', visible: filter !== 'ground', color: [1, 1, 1, 1] },
    DEFAULT: { name: '未知', visible: filter === 'all', color: [1, 1, 1, 1] },
  }
}

const classified = new WeakMap<object, GroundLabels>()

export function classifyVisibleNodes(cloud: any, sourceName: string, labels: GroundLabels) {
  for (const node of cloud.visibleNodes ?? []) {
    const geometry = node.geometryNode?.geometry
    const attributes = geometry?.attributes
    if (!attributes || classified.get(geometry) === labels) continue
    const source = attributes[sourceName]?.potree?.preciseBuffer
    const output = attributes.classification
    if (!source || !output) continue
    for (let index = 0; index < source.length; index++) {
      const value = source[index]
      output.array[index] = labels.ground.has(value) ? 1 : labels.nonGround.has(value) ? 2 : 0
    }
    output.needsUpdate = true
    classified.set(geometry, labels)
  }
}

export function defaultCloudColor(attributes: PointCloudAttributes): CloudColor {
  if (attributes.intensity) return 'intensity'
  return attributes.color ? 'original' : 'height'
}

// Potree divides by the range length. Keep the UI in source units, even when
// both endpoints are identical.
function renderRange([min, max]: IntensityRange): IntensityRange {
  if (min !== max) return [min, max]
  const halfWidth = Math.max(Math.abs(min) * 1e-6, 1e-20)
  return [min - halfWidth, max + halfWidth]
}

function colorAt(gradient: [number, any][], fraction: number) {
  const end = gradient.findIndex(([position]) => position >= fraction)
  if (end <= 0) return gradient[end === 0 ? 0 : gradient.length - 1][1]
  const [left, color] = gradient[end - 1]
  const [right, nextColor] = gradient[end]
  return color.clone().lerp(nextColor, (fraction - left) / (right - left))
}

export function applyCloudDisplay(
  material: any, attributes: PointCloudAttributes, color: CloudColor,
  range: IntensityRange, pointSize: number, fixedPointSize: number,
  gamma = 1, opacity = 1,
) {
  material.pointSizeType = fixedPointSize
  material.size = pointSize
  material.minSize = 1
  material.maxSize = 12
  material.intensityGamma = gamma
  material.opacity = opacity
  if (color === 'intensity' && attributes.intensity) {
    const { name, range: sourceRange } = attributes.intensity
    if (sourceRange[0] === sourceRange[1]) {
      // Potree's scalar decoder also normalizes against the metadata range.
      // Bypass that buffer when every source value is the same.
      const [min, max] = range
      const value = sourceRange[0]
      const fraction = value < min ? 0 : value > max ? 1 : max === min ? 0.5 : (value - min) / (max - min)
      material.color = colorAt(material.gradient, fraction ** gamma)
      material.activeAttributeName = 'color'
      return
    }
    if (name === 'intensity') material.intensityRange = renderRange(range)
    else material.setRange(name, renderRange(range))
    material.activeAttributeName = name
    return
  }
  material.activeAttributeName = color === 'original' && attributes.color ? 'rgba' : 'elevation'
}
