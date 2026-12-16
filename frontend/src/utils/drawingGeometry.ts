import type { MapPosition } from '../api'

export function horizontalDistances(points: MapPosition[]): number[] {
  return points.slice(1).map(([x, y], index) => Math.hypot(x - points[index][0], y - points[index][1]))
}

const epsilon = 1e-8
const sameXY = (a: MapPosition, b: MapPosition) => Math.hypot(a[0] - b[0], a[1] - b[1]) < epsilon

function orientation([ax, ay]: MapPosition, [bx, by]: MapPosition, [cx, cy]: MapPosition) {
  const cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
  return Math.abs(cross) <= epsilon ? 0 : Math.sign(cross)
}

function between([ax, ay]: MapPosition, [bx, by]: MapPosition, [cx, cy]: MapPosition) {
  return cx >= Math.min(ax, bx) - epsilon && cx <= Math.max(ax, bx) + epsilon &&
    cy >= Math.min(ay, by) - epsilon && cy <= Math.max(ay, by) + epsilon
}

function segmentsIntersect(a: MapPosition, b: MapPosition, c: MapPosition, d: MapPosition) {
  const abc = orientation(a, b, c)
  const abd = orientation(a, b, d)
  const cda = orientation(c, d, a)
  const cdb = orientation(c, d, b)
  return abc * abd < 0 && cda * cdb < 0 ||
    abc === 0 && between(a, b, c) || abd === 0 && between(a, b, d) ||
    cda === 0 && between(c, d, a) || cdb === 0 && between(c, d, b)
}

export function closePolygon(points: MapPosition[]): MapPosition[] {
  if (points.some(point => !point.every(Number.isFinite))) throw new Error('顶点坐标无效')
  const vertices = points.filter((point, index) => index === 0 || !sameXY(point, points[index - 1]))
  if (vertices.length > 1 && sameXY(vertices[0], vertices[vertices.length - 1])) vertices.pop()
  if (vertices.length < 3) throw new Error('至少需要三个不同的有效顶点')
  const ring = [...vertices, vertices[0]]
  const [x0, y0] = ring[0]
  let doubleArea = 0
  for (let i = 0; i < vertices.length; i++) {
    const a = ring[i], b = ring[i + 1]
    doubleArea += (a[0] - x0) * (b[1] - y0) - (b[0] - x0) * (a[1] - y0)
    for (let j = i + 2; j < vertices.length; j++) {
      if (i === 0 && j === vertices.length - 1) continue
      if (segmentsIntersect(a, b, ring[j], ring[j + 1])) throw new Error('多边形边界自相交')
    }
  }
  if (Math.abs(doubleArea) <= epsilon) throw new Error('多边形面积过小或顶点共线')
  return ring
}
