import { getDirectionalMarking, getLanelet, getLaneletRelations, getLinestring, getRegulatoryElement, listTrafficLights } from '../api'
import { MARKING_DIRECTIONS } from './directionalMarking'
import type { AnnotationSelection } from './DrawingManager'

export interface AnnotationDetail {
  label: string
  attrs: Record<string, string>
  paths: { label: string; coords: number[]; lineId?: number; pointIds?: number[] }[]
  revision?: number
  relations: { label: string; ids: number[] }[]
}

export async function annotationDetail(target: AnnotationSelection): Promise<AnnotationDetail> {
  switch (target.kind) {
    case 'line': {
      const line = await getLinestring(target.id)
      return {
        label: 'LineString', attrs: line.attrs, revision: line.revision,
        paths: [{ label: '坐标', coords: line.coords, lineId: line.id, pointIds: line.point_ids }],
        relations: [{ label: '关联车道', ids: line.lanelet_ids ?? [] }],
      }
    }
    case 'lanelet': {
      const [lane, links] = await Promise.all([
        getLanelet(target.id),
        getLaneletRelations(target.id).catch(() => null),
      ])
      return {
        label: 'Lanelet',
        attrs: { direction: 'forward', ...lane.attrs },
        revision: lane.revision,
        paths: [
          { label: '左边界', coords: lane.left_coords, lineId: lane.left_id, pointIds: lane.left_point_ids },
          { label: '右边界', coords: lane.right_coords, lineId: lane.right_id, pointIds: lane.right_point_ids },
          ...(lane.centerline ? [{ label: lane.centerline.source === 'generated' ? '自动中心线' : '已有中心线',
            coords: lane.centerline.coords }] : []),
        ],
        relations: [
          { label: '左边界 ID', ids: [lane.left_id] },
          { label: '右边界 ID', ids: [lane.right_id] },
          { label: '前驱', ids: links?.predecessor ?? [] },
          { label: '后继', ids: links?.successor ?? [] },
        ],
      }
    }
    case 'traffic-light': {
      const light = (await listTrafficLights()).find(item => item.id === target.id)
      if (!light) throw new Error('交通灯已不存在')
      return {
        label: '交通灯', attrs: light.attrs,
        paths: [{ label: '坐标', coords: light.position }],
        relations: [{ label: '受控车道', ids: light.lanelet_id === null ? [] : [light.lanelet_id] }],
      }
    }
    case 'regulatory': {
      const rule = await getRegulatoryElement(target.id)
      return {
        label: '规则元素', attrs: { ...rule.attrs, type: rule.type },
        paths: [], relations: [{ label: '关联车道', ids: rule.lanelet_ids }],
      }
    }
    case 'directional-marking': {
      const marking = await getDirectionalMarking(target.id)
      return {
        label: '路面导向标线', attrs: { 导向: MARKING_DIRECTIONS[marking.direction] },
        paths: [{ label: '包络角点', coords: marking.corners.flat() }], relations: [],
      }
    }
    case 'point':
    case 'polygon':
    case 'area':
      throw new Error('请从当前地图读取原生要素')
    case 'hd-feature':
      throw new Error('请从当前地图读取要素属性')
  }
}
