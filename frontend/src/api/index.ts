import axios from 'axios'
import type { FeatureInput, FeatureRecord } from '../utils/hdFeatures'
import type { ReferenceLayer } from '../utils/referenceLayerScene'

export const projectId = new URLSearchParams(window.location.search).get('project')

const http = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: projectId && /^(default|[0-9a-f]{32})$/.test(projectId) ? { 'X-Map-Project': projectId } : undefined,
})

let pendingProjectWrites = 0
function tracksProjectWrite(method: string | undefined) {
  return !!projectId && ['post', 'put', 'patch', 'delete'].includes(method ?? '')
}

export function hasPendingProjectWrites() {
  return pendingProjectWrites > 0
}

http.interceptors.request.use(config => {
  if (tracksProjectWrite(config.method)) pendingProjectWrites++
  return config
}, undefined, { synchronous: true })

// 统一错误处理:提取后端 detail,简化组件层代码
http.interceptors.response.use(
  (response) => {
    if (tracksProjectWrite(response.config.method)) pendingProjectWrites--
    return response
  },
  (error) => {
    if (tracksProjectWrite(error.config?.method)) pendingProjectWrites--
    let message = '网络异常,请检查后端服务'
    if (error.response) {
      const status = error.response.status
      const detail = error.response.data?.detail || error.response.data?.message
      if (detail) {
        message = detail
      } else if (status === 404) {
        message = '请求的资源不存在(404)'
      } else if (status === 413) {
        message = '文件过大(413)'
      } else if (status === 415) {
        message = '不支持的格式(415)'
      } else if (status >= 500) {
        message = `后端服务错误(${status})`
      } else if (status === 401 || status === 403) {
        message = '权限不足'
      }
    } else if (error.code === 'ECONNABORTED') {
      message = '请求超时,请重试或检查网络'
    } else if (!window.navigator.onLine) {
      message = '网络已断开,请检查网络连接'
    }
    return Promise.reject(new Error(message))
  }
)

export interface MapProject {
  id: string
  name: string
  pointcloud: string | null
  has_vectors: boolean
  pointcloud_ready: boolean
  status: ProjectStatus
  updated_at: string | null
  pending_feedback_count: number
}

export type ProjectCompletion = 'in_progress' | 'completed'
export type ProjectStatus = ProjectCompletion | 'needs_changes'

export interface ProjectFeedback {
  id: string
  content: string
  created_at: string
  resolved_at: string | null
}

interface ProjectFeedbackResponse {
  project: MapProject
  items: ProjectFeedback[]
}

export async function updateProject(id: string, fields: { name?: string; status?: ProjectCompletion }): Promise<MapProject> {
  const { data } = await http.patch(`/projects/${encodeURIComponent(id)}`, fields)
  return data
}

export async function listProjectFeedback(id: string): Promise<ProjectFeedbackResponse> {
  const { data } = await http.get(`/projects/${encodeURIComponent(id)}/feedback`)
  return data
}

export async function addProjectFeedback(id: string, content: string): Promise<ProjectFeedbackResponse> {
  const { data } = await http.post(`/projects/${encodeURIComponent(id)}/feedback`, { content })
  return data
}

export async function resolveProjectFeedback(id: string, feedbackId: string): Promise<ProjectFeedbackResponse> {
  const { data } = await http.put(`/projects/${encodeURIComponent(id)}/feedback/${encodeURIComponent(feedbackId)}/resolved`)
  return data
}

export async function listProjects(): Promise<MapProject[]> {
  const { data } = await http.get('/projects')
  return data.items
}

export async function getProject(id: string): Promise<MapProject> {
  const { data } = await http.get(`/projects/${encodeURIComponent(id)}`)
  return data
}

export async function bindDefaultPointcloud(pointcloud: string): Promise<MapProject> {
  const { data } = await http.put('/projects/default/pointcloud', { pointcloud })
  return data
}

export async function createProject(name: string, pointcloud: string, sourceProject: string | null): Promise<MapProject> {
  const { data } = await http.post('/projects', { name, pointcloud, source_project: sourceProject })
  return data
}

export interface HealthInfo {
  status: string
  lanelet2_available: boolean
  origin: { lat: number; lon: number; alt: number }
  data_dir: string
  potreeconverter: boolean
}

export interface PointCloudItem {
  name: string
  url: string
  attributes?: PointCloudAttributes
}

interface PointCloudAttribute {
  name: string
}

export interface PointCloudAttributes {
  color?: PointCloudAttribute
  intensity?: PointCloudAttribute & { range: [number, number] }
  label?: PointCloudAttribute
  alpha?: PointCloudAttribute & { scale: number }
}

export interface FileItem {
  name: string
  ext: string
  size: number
  created_at: number
  has_las: boolean
  converted: boolean
  status: string  // 'done' | 'pending' | 'raw'
}

export interface ConvertStatus {
  status: string  // 'pending' | 'converting' | 'done' | 'error' | 'unknown'
  stage: string
  progress: number
  message: string
}

// 健康检查
export async function getHealth(): Promise<HealthInfo> {
  const { data } = await http.get('/health')
  return data
}

// 点云列表(已转换为 Potree 格式)
export async function listPointclouds(): Promise<PointCloudItem[]> {
  const { data } = await http.get('/pointclouds')
  return data.items
}

// 统一文件列表(raw + 转换状态)
export async function listFiles(): Promise<FileItem[]> {
  const { data } = await http.get('/files')
  return data.items
}

// 上传点云(自动转换)
export async function uploadPointcloud(
  file: File,
  autoConvert = true,
): Promise<{ saved: string; size: number; name: string; task_id: string | null }> {
  const form = new FormData()
  form.append('file', file)
  const { data } = await http.post('/pointclouds/upload', form, {
    params: { auto_convert: autoConvert },
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,  // 上传大文件 5 分钟
  })
  return data
}

// 查询转换状态
export async function getConvertStatus(name: string): Promise<ConvertStatus> {
  const { data } = await http.get(`/pointclouds/${name}/status`)
  return data
}

// 手动触发转换(无需重新上传)
export async function convertPointcloud(name: string): Promise<{ task_id: string; name: string; message: string }> {
  const { data } = await http.post(`/pointclouds/${name}/convert`, undefined, { timeout: 120000 })
  return data
}

// SSE 订阅转换进度(返回 EventSource,调用方负责关闭)
export function subscribeProgress(name: string, onMessage: (s: ConvertStatus) => void): EventSource {
  const es = new EventSource(`/api/pointclouds/${name}/progress`)
  es.onmessage = (ev) => {
    try {
      onMessage(JSON.parse(ev.data))
    } catch (e) {
      console.error('SSE parse error:', e)
    }
  }
  return es
}

// 删除点云
export async function deletePointcloud(name: string): Promise<{ deleted: string[] }> {
  const { data } = await http.delete(`/pointclouds/${name}`)
  return data
}

// 下载点云文件(返回下载 URL,触发浏览器下载)
export function downloadUrl(name: string, which: 'pcd' | 'las' | 'laz' | 'ply' = 'pcd'): string {
  return `/api/pointclouds/${name}/download?which=${which}`
}

// 重命名
export async function renamePointcloud(name: string, newName: string) {
  const { data } = await http.post(`/pointclouds/${name}/rename`, { new_name: newName })
  return data
}

// LineString CRUD
export async function createLinestring(coords: number[], attrs?: Record<string, string>, laneletId?: number, requestId?: string) {
  const { data } = await http.post<{ id: number }>('/linestrings', { coords, attrs, lanelet_id: laneletId, request_id: requestId })
  return data
}

export async function listLinestrings(): Promise<{
  id: number; coords: number[]; type: string; subtype: string; attributes: Record<string, string>
}[]> {
  const { data } = await http.get('/linestrings')
  return data.items.map((line: any) => ({
    ...line, type: line.attributes?.type ?? line.type ?? 'line_thin',
    subtype: line.attributes?.subtype ?? line.subtype ?? '',
  }))
}

export type MarkingDirection = 'straight' | 'left' | 'right' | 'straight_left' | 'straight_right'
export type MapPosition = [number, number, number]
export interface DirectionalMarkingInput {
  center: MapPosition
  direction: MarkingDirection
  heading_deg: number
  length: number
  width: number
}
export interface DirectionalMarking extends DirectionalMarkingInput {
  id: number
  corners: MapPosition[]
}

export async function listDirectionalMarkings(): Promise<DirectionalMarking[]> {
  const { data } = await http.get('/directional_markings')
  return data.items
}

export async function getDirectionalMarking(id: number): Promise<DirectionalMarking> {
  const { data } = await http.get(`/directional_markings/${id}`)
  return data
}

export async function createDirectionalMarking(marking: DirectionalMarkingInput): Promise<DirectionalMarking> {
  const { data } = await http.post('/directional_markings', marking)
  return data
}

export async function updateDirectionalMarking(id: number, marking: DirectionalMarkingInput): Promise<DirectionalMarking> {
  const { data } = await http.put(`/directional_markings/${id}`, marking)
  return data
}

export async function deleteDirectionalMarking(id: number): Promise<void> {
  await http.delete(`/directional_markings/${id}`)
}

export async function listHdFeatures(): Promise<FeatureRecord[]> {
  const { data } = await http.get('/features')
  return data.items
}

export async function saveHdFeature(feature: FeatureInput, id?: number): Promise<FeatureRecord> {
  const { data } = id === undefined ? await http.post('/features', feature) : await http.put(`/features/${id}`, feature)
  return data
}

export async function deleteHdFeature(id: number): Promise<void> {
  await http.delete(`/features/${id}`)
}

export async function setBoundaryRoles(id: number, roles: ('road' | 'lane')[]) {
  await http.put(`/linestrings/${id}/roles`, { roles })
}

export async function getEffectiveSpeed(id: number, station: number, direction: 'forward' | 'backward') {
  const { data } = await http.get(`/lanelets/${id}/effective_speed`, { params: { station, direction } })
  return data.limit as (FeatureRecord & { kmh: number }) | null
}

export async function listReferenceLayers(): Promise<ReferenceLayer[]> {
  const { data } = await http.get('/reference_layers')
  return data.items
}

export async function getReferenceTiles(id: string, viewport: [number, number, number, number], zoom?: number): Promise<{
  tiles: { id: string; coords: MapPosition[]; url: string | null }[]
  reason: string
}> {
  const [min_x, min_y, max_x, max_y] = viewport
  const { data } = await http.get(`/reference_layers/${id}/tiles`, { params: { min_x, min_y, max_x, max_y, zoom } })
  return data
}

export async function getReferenceVectors(id: string): Promise<{
  points: { id: string; position: MapPosition; text?: string }[]
  paths: MapPosition[][]
}> {
  const { data } = await http.get(`/reference_layers/${id}/vectors`)
  return data
}

// Lanelet CRUD
export interface LaneletPreview {
  revision: number
  left_id: number
  right_id: number
  left_coords: number[]
  right_coords: number[]
}

export async function previewLanelet(leftId: number, rightId: number): Promise<LaneletPreview> {
  const { data } = await http.get('/lanelets/preview', { params: { left_id: leftId, right_id: rightId } })
  return data
}

export async function createLanelet(leftId: number, rightId: number, attrs?: Record<string, string>, revision?: number) {
  const { data } = await http.post<{ id: number }>('/lanelets', { left_id: leftId, right_id: rightId, attrs, revision })
  return data
}

export async function listLanelets() {
  const { data } = await http.get('/lanelets')
  return data.items
}

// ---------------- Lanelet 扩展 CRUD ----------------

/** Lanelet 列表项(不含坐标) */
export interface LaneletItem {
  id: number
  left_id: number
  right_id: number
  attrs: Record<string, string>
}

/** Lanelet 几何数据(含左右边界坐标,用于前端可视化) */
export interface LaneletGeometry {
  id: number
  left_id?: number
  right_id?: number
  left_coords: number[]
  right_coords: number[]
  left_point_ids?: number[]
  right_point_ids?: number[]
  attrs: Record<string, string>
  revision?: number
  centerline?: { id: number; coords: number[]; source: 'generated' | 'existing' } | null
}

/** Lanelet 拓扑关系 */
export interface LaneletRelations {
  id: number
  predecessor: number[]
  successor: number[]
}

/** 获取单个 Lanelet(含左右边界坐标) */
export async function getLanelet(
  id: number,
): Promise<LaneletItem & LaneletGeometry> {
  const { data } = await http.get(`/lanelets/${id}`)
  return data
}

/** 更新 Lanelet 的左右边界或属性 */
export async function updateLanelet(
  id: number,
  data: { left_id?: number; right_id?: number; attrs?: Record<string, string> },
) {
  const res = await http.put(`/lanelets/${id}`, data)
  return res.data
}

/** 删除单个 Lanelet */
export async function deleteLanelet(id: number) {
  const { data } = await http.delete(`/lanelets/${id}`)
  return data
}

/** 获取单个 Lanelet 的几何数据(左右边界坐标) */
export async function getLaneletGeometry(id: number): Promise<LaneletGeometry> {
  const { data } = await http.get(`/lanelets/${id}/geometry`)
  return data
}

/** 列出所有 Lanelet 的几何数据(一次拉取,用于前端批量可视化) */
export async function listLaneletsWithGeometry(): Promise<LaneletGeometry[]> {
  const { data } = await http.get('/lanelets/geometry')
  return data.items
}

/** 设置 Lanelet 的前驱/后继关系 */
export async function setLaneletRelations(
  id: number,
  predecessor: number[],
  successor: number[],
) {
  const { data } = await http.put(`/lanelets/${id}/relations`, { predecessor, successor })
  return data
}

/** 获取单个 Lanelet 的前驱/后继关系 */
export async function getLaneletRelations(id: number): Promise<LaneletRelations> {
  const { data } = await http.get(`/lanelets/${id}/relations`)
  return data
}

/** 获取所有 Lanelet 的拓扑关系(用于关系编辑时的候选列表) */
export async function getAllLaneletRelations(): Promise<LaneletRelations[]> {
  const { data } = await http.get('/lanelets/relations')
  return data.items
}

// ---------------- 拓扑关系自动建议 ----------------

/** 拓扑连接建议项 */
export interface TopologySuggestion {
  from_id: number
  to_id: number
  distance: number
  relation: string
  message: string
}

/** 自动建议 Lanelet 之间的前驱/后继关系 */
export async function suggestTopology(maxDistance: number = 5.0): Promise<TopologySuggestion[]> {
  const { data } = await http.get('/lanelets/suggest_topology', { params: { max_distance: maxDistance } })
  return data.suggestions
}

/** 批量应用拓扑建议 */
export async function applyTopologySuggestions(
  suggestions: TopologySuggestion[],
): Promise<{ applied: number; failed: number }> {
  const { data } = await http.post('/lanelets/apply_suggestions', { suggestions })
  return data
}

// ---------------- LineString 扩展 CRUD ----------------

/** LineString 完整数据(含坐标与属性) */
export interface LineStringItem {
  id: number
  coords: number[]
  attrs: Record<string, string>
  revision?: number
  point_ids: number[]
  lanelet_ids?: number[]
}

export interface BoundaryVertex {
  id: number
  coords: MapPosition
  revision: number
  line_ids: number[]
  lanelet_ids: number[]
}

export interface VertexMove extends BoundaryVertex {
  original: MapPosition
  lines: { id: number; coords: number[] }[]
  lanes: LaneletGeometry[]
}

export interface CenterlineReport {
  valid: number
  generated: number
  updated: number
  skipped: number
  errors: { id: number; reason: string }[]
  lanes: LaneletGeometry[]
}

export async function getBoundaryVertex(lineId: number, pointId: number): Promise<BoundaryVertex> {
  const { data } = await http.get(`/linestrings/${lineId}/vertices/${pointId}`)
  return data
}

export async function moveBoundaryVertex(
  lineId: number, pointId: number, revision: number, coords: MapPosition,
): Promise<VertexMove> {
  const { data } = await http.put(`/linestrings/${lineId}/vertices/${pointId}`, { revision, coords })
  return data
}

export async function generateCenterlines(laneletId?: number): Promise<CenterlineReport> {
  const { data: { revision } } = await http.get('/geometry-revision')
  const { data } = await http.post('/centerlines', { revision, lanelet_id: laneletId })
  return data
}

export interface BoundarySmoothing {
  id: number
  revision: number
  original: number[]
  candidate: number[]
  max_displacement: number
  anchor_indices: number[]
  lanelet_ids: number[]
}

export interface BoundaryGeometryEdit {
  id: number
  revision: number
  coords: number[]
  lanes: LaneletGeometry[]
}

export async function previewBoundarySmoothing(id: number, strength: number, maxOffset: number): Promise<BoundarySmoothing> {
  const { data } = await http.post(`/linestrings/${id}/smooth/preview`, { strength, max_offset: maxOffset })
  return data
}

export async function commitBoundarySmoothing(
  id: number, revision: number, strength: number, maxOffset: number,
): Promise<BoundaryGeometryEdit> {
  const { data } = await http.post(`/linestrings/${id}/smooth`, { revision, strength, max_offset: maxOffset })
  return data
}

export async function restoreBoundaryGeometry(
  id: number, revision: number, coords: number[], maxOffset: number,
): Promise<BoundaryGeometryEdit> {
  const { data } = await http.put(`/linestrings/${id}/smooth/geometry`, { revision, coords, max_offset: maxOffset })
  return data
}

/**
 * 更新指定 LineString 的坐标 / 属性
 * @param id LineString 后端 id
 * @param coords 新坐标(仅改属性时传 undefined)
 * @param attrs 新属性(仅改坐标时传 undefined)
 */
export async function updateLinestring(
  id: number,
  coords?: number[],
  attrs?: Record<string, string>,
) {
  const payload: Record<string, unknown> = {}
  if (coords !== undefined) payload.coords = coords
  if (attrs !== undefined) payload.attrs = attrs
  const { data } = await http.put(`/linestrings/${id}`, payload)
  return data
}

/** 删除指定 LineString */
export async function deleteLinestring(id: number) {
  const { data } = await http.delete(`/linestrings/${id}`)
  return data
}

/** 获取单条 LineString */
export async function getLinestring(id: number): Promise<LineStringItem> {
  const { data } = await http.get(`/linestrings/${id}`)
  return { ...data, attrs: data.attrs ?? data.attributes ?? {} }
}

export type BoundaryRole = 'road' | 'lane'
export interface LineProperties {
  type: string
  subtype: string
  roles: BoundaryRole[]
}

export async function updateLineProperties(id: number, properties: LineProperties): Promise<LineStringItem> {
  const { data } = await http.put(`/linestrings/${id}/properties`, properties)
  return { ...data, attrs: data.attributes ?? {} }
}

/** 保存当前地图到 JSON 文件(默认后端路径) */
export async function saveMap(path?: string) {
  const { data } = await http.post('/linestrings/save', { path })
  return data
}

/** 从 JSON 文件加载地图(默认后端路径) */
export async function loadMap(path?: string) {
  const { data } = await http.post('/linestrings/load', { path })
  return data
}

/** 保存当前所有标注到默认地图文件(新 API,含 RE) */
export async function saveMapAll(): Promise<{ path: string; linestring_count: number; lanelet_count: number; message: string }> {
  const { data } = await http.post('/map/save', undefined, { timeout: 120000 })
  return data
}

/** 从默认地图文件加载所有标注(新 API,含 RE) */
export async function loadMapAll(): Promise<{ path: string; linestring_count: number; lanelet_count: number }> {
  const { data } = await http.post('/map/load', undefined, { timeout: 120000 })
  return data
}

/** 获取当前地图状态 */
export async function getMapInfo(): Promise<{ map_exists: boolean; linestring_count: number; lanelet_count: number; directional_marking_count?: number; map_file: string }> {
  const { data } = await http.get('/map/health')
  return data
}

/** 清空所有 LineString */
export async function clearLinestrings() {
  const { data } = await http.delete('/linestrings')
  return data
}

// ---------------- OSM 导入 / 导出 ----------------

/** 导出结果 */
export interface ExportResult {
  path: string
  filename: string
  size: number
  download_url: string
  report_url?: string
}

export type ExportFormat = 'lanelet2' | 'opendrive'
export interface ExportReport {
  format: ExportFormat
  revision: number
  blocked: boolean
  confirmation_required: boolean
  items: { object_id?: number; status: 'native' | 'extension' | 'approximation' | 'sidecar' | 'blocked'; message: string }[]
}

export async function getExportPreflight(format: ExportFormat): Promise<ExportReport> {
  const { data } = await http.get('/export/preflight', { params: { format }, timeout: 120000 })
  return data
}

export async function exportMapFormat(format: ExportFormat, revision: number, confirmed: boolean): Promise<ExportResult> {
  const { data } = await http.post('/export', { format, revision, confirmed }, { timeout: 120000 })
  return data
}

/** 导入统计 */
export interface ImportStats {
  linestring_count: number
  lanelet_count: number
  regulatory_count: number
}

/** 导出当前地图为 Lanelet2 .osm 文件
 * path 为空时后端默认输出到 data/exports/map_<timestamp>.osm
 */
export async function exportOsm(path?: string): Promise<ExportResult> {
  const { data } = await http.post('/export', { path }, { timeout: 120000 })
  return data
}

/** 导入 .osm 文件(会清空当前地图后重建) */
export async function importOsm(path: string): Promise<ImportStats> {
  const { data } = await http.post('/import', { path }, { timeout: 120000 })
  return data
}

/** 构造导出文件下载 URL(配合 exportOsm 返回的 filename 使用) */
export function exportDownloadUrl(filename: string): string {
  return `/api/export/download/${filename}`
}

/** 触发浏览器下载(创建临时 <a> 标签并点击) */
export function triggerDownload(url: string, filename?: string): void {
  const a = document.createElement('a')
  a.href = url
  if (filename) a.download = filename
  a.click()
}

// ---------------- 校验: 拓扑 / 几何 ----------------

export interface TopologyIssue {
  type: 'isolated' | 'dangling' | 'direction_conflict'
  lanelet_id: number
  message: string
}

export interface GeometryIssue {
  type: 'overlap' | 'self_intersect' | 'boundary_cross'
  id: number
  message: string
}

/** 拓扑校验(孤立车道 / 断头路 / 方向冲突) */
export async function validateTopology(): Promise<TopologyIssue[]> {
  const { data } = await http.get('/validate/topology')
  return data.items
}

/** 几何校验(LineString 重叠 / 自相交 / Lanelet 左右边界交叉) */
export async function validateGeometry(): Promise<GeometryIssue[]> {
  const { data } = await http.get('/validate/geometry')
  return data.items
}

// ---------------- 坐标系原点配置 ----------------

/** 投影器类型字面量 */
export type ProjectorType = 'utm' | 'mgrs'

export interface OriginConfig {
  lat: number
  lon: number
  alt: number
  confirmed?: boolean
  /** 当前投影器类型:'utm' 或 'mgrs' */
  projector_type: ProjectorType | string
  /** 当前 lanelet2 版本是否支持 MGRS 投影(不支持时前端应禁用 mgrs 选项) */
  mgrs_available: boolean
}

/** 获取当前投影原点与投影器类型 */
export async function getOrigin(): Promise<OriginConfig> {
  const { data } = await http.get('/config/origin')
  return data
}

/** 获取当前投影原点与投影器类型(语义别名) */
export async function getOriginConfig(): Promise<OriginConfig> {
  return getOrigin()
}

/** 设置投影原点(WGS84 经纬度 + 高程),可选切换 projector 类型 */
export async function setOrigin(
  lat: number,
  lon: number,
  alt = 0,
  projectorType?: ProjectorType | string,
): Promise<OriginConfig> {
  const payload: Record<string, unknown> = { lat, lon, alt }
  if (projectorType !== undefined) payload.projector_type = projectorType
  const { data } = await http.put('/config/origin', payload)
  return data
}

/** 设置投影配置(部分字段,未提供的字段保持不变) */
export async function setOriginConfig(config: Partial<OriginConfig>): Promise<OriginConfig> {
  const payload: Record<string, unknown> = {}
  if (config.lat !== undefined) payload.lat = config.lat
  if (config.lon !== undefined) payload.lon = config.lon
  if (config.alt !== undefined) payload.alt = config.alt
  if (config.projector_type !== undefined) payload.projector_type = config.projector_type
  const { data } = await http.put('/config/origin', payload)
  return data
}

// ============================================================
//  Regulatory Element API(交通规则元素)
// ============================================================

/** Regulatory Element 类型 */
export type RegulatoryElementType =
  | 'traffic_light'
  | 'stop_line'
  | 'crosswalk'
  | 'traffic_sign'
  | 'parking'
  | 'pedestrian'
  | 'priority'

/** Regulatory Element 数据结构 */
export interface RegulatoryElement {
  id: number
  /** 元素类型:traffic_light / stop_line / crosswalk / traffic_sign / parking / pedestrian / priority */
  type: RegulatoryElementType | string
  /** 关联的 Lanelet id 列表 */
  lanelet_ids: number[]
  /** 附加属性(如 sign_type / state / color 等) */
  attrs: Record<string, string>
}

/** 创建 Regulatory Element */
export async function createRegulatoryElement(
  type: string,
  lanelet_ids: number[],
  attrs: Record<string, string> = {},
): Promise<RegulatoryElement> {
  const { data } = await http.post('/regulatory_elements', {
    type,
    lanelet_ids,
    attrs,
  })
  return data
}

/** 列出所有 Regulatory Element */
export async function listRegulatoryElements(): Promise<RegulatoryElement[]> {
  const { data } = await http.get('/regulatory_elements')
  return data.items
}

/** 获取单个 Regulatory Element */
export async function getRegulatoryElement(id: number): Promise<RegulatoryElement> {
  const { data } = await http.get(`/regulatory_elements/${id}`)
  return data
}

/** 更新 Regulatory Element */
export async function updateRegulatoryElement(
  id: number,
  payload: {
    type?: string
    lanelet_ids?: number[]
    attrs?: Record<string, string>
  },
): Promise<RegulatoryElement> {
  const { data } = await http.put(`/regulatory_elements/${id}`, payload)
  return data
}

/** 删除 Regulatory Element */
export async function deleteRegulatoryElement(id: number) {
  const { data } = await http.delete(`/regulatory_elements/${id}`)
  return data
}

// ============================================================
//  Traffic Light API(红绿灯)
// ============================================================

/** 红绿灯数据结构 */
export interface TrafficLight {
  id: number
  /** 世界坐标 [x, y, z] */
  position: [number, number, number]
  /** 朝向(欧拉角,弧度)[x, y, z] */
  orientation: [number, number, number]
  /** 关联的 Lanelet id(可空) */
  lanelet_id: number | null
  /** 附加属性(state / color 等) */
  attrs: Record<string, string>
}

/** 创建红绿灯 */
export async function createTrafficLight(
  position: [number, number, number],
  orientation: [number, number, number] = [0, 0, 0],
  lanelet_id: number | null = null,
  attrs: Record<string, string> = {},
): Promise<TrafficLight> {
  const { data } = await http.post('/traffic_lights', {
    position,
    orientation,
    lanelet_id,
    attrs,
  })
  return data
}

/** 列出所有红绿灯 */
export async function listTrafficLights(): Promise<TrafficLight[]> {
  const { data } = await http.get('/traffic_lights')
  return data.items
}

/** 删除红绿灯 */
export async function deleteTrafficLight(id: number) {
  const { data } = await http.delete(`/traffic_lights/${id}`)
  return data
}

// ============================================================
//  Stop Line API(停止线)
// ============================================================

/** 停止线数据结构 */
export interface StopLine {
  id: number
  /** 构成停止线的 LineString id */
  linestring_id: number
  /** 关联的 Lanelet id */
  lanelet_id: number
  /** 关联的红绿灯 id(可空) */
  traffic_light_id: number | null
  attrs: Record<string, string>
}

/** 创建停止线 */
export async function createStopLine(
  linestring_id: number,
  lanelet_id: number,
  traffic_light_id: number | null = null,
): Promise<StopLine> {
  const { data } = await http.post('/stop_lines', {
    linestring_id,
    lanelet_id,
    traffic_light_id,
  })
  return data
}

/** 列出所有停止线 */
export async function listStopLines(): Promise<StopLine[]> {
  const { data } = await http.get('/stop_lines')
  return data.items
}

/** 删除停止线 */
export async function deleteStopLine(id: number) {
  const { data } = await http.delete(`/stop_lines/${id}`)
  return data
}

/**
 * 根据车道方向生成与车道垂直的停止线坐标
 * @param laneletId 关联的车道 ID
 * @param offset 沿车道方向的偏移量(米),正值向车道终点方向
 * @param width 停止线宽度(米),留空则自动取车道宽度
 * @returns [x1, y1, z1, x2, y2, z2] 两个端点的坐标
 */
export async function generateStopLine(
  laneletId: number,
  offset: number = 0,
  width?: number,
): Promise<number[]> {
  const { data } = await http.post(`/lanelets/${laneletId}/generate_stop_line`, {
    lanelet_id: laneletId,
    offset,
    width,
  })
  return data.coords
}

// 注:导出/导入/校验/原点 API 见本文件上方已定义的
// exportOsm / importOsm / exportDownloadUrl / validateTopology / validateGeometry / getOrigin / setOrigin

export type MapImportFormat = 'lanelet2' | 'opendrive'
export type MapImportDecision = 'replace' | 'discard' | 'save'
export interface ImportFrame { lat: number; lon: number; alt: number; projector: string; confirmed: boolean }
export interface MapImportReport {
  filename: string
  format: MapImportFormat
  frame: ImportFrame
  current_frame: ImportFrame
  current_revision: number
  current_counts: Record<string, number>
  counts?: Record<string, number>
  has_unsaved_edits: boolean
  candidate_id: string | null
  expires_at?: number
  blockers: string[]
  differences?: string[]
  geo_reference?: string | null
  source_ids?: Record<string, Array<Record<string, string | number>>>
  max_plan_error_m?: number | null
}

function exchangeUpload(file: File, settings: Record<string, string | number | boolean>): FormData {
  const form = new FormData()
  form.append('file', file)
  for (const [key, value] of Object.entries(settings)) form.append(key, String(value))
  return form
}

export async function preflightMapImport(file: File, format: MapImportFormat, frame: ImportFrame): Promise<MapImportReport> {
  const { data } = await http.post('/map/import/preflight', exchangeUpload(file, {format, ...frame}), {timeout: 120000})
  return data
}

export async function commitMapImport(candidate: string, decision: MapImportDecision): Promise<{ backup: string | null }> {
  const { data } = await http.post(`/map/import/${candidate}/commit`, {decision}, {timeout: 120000})
  return data
}

export async function cancelMapImport(candidate: string) {
  await http.delete(`/map/import/${candidate}`)
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  triggerDownload(url, filename)
  setTimeout(() => URL.revokeObjectURL(url), 30000)
}

export async function downloadMapImportBackup(id: string) {
  const { data } = await http.get(`/map/import/backups/${id}`, {responseType: 'blob'})
  downloadBlob(data, `map-backup-${id.slice(0, 8)}.json`)
}

export function downloadImportReport(report: MapImportReport) {
  const { candidate_id, ...publicReport } = report
  downloadBlob(new Blob([JSON.stringify(publicReport, null, 2)], {type: 'application/json'}), 'map-import-report.json')
}

export async function importTrajectory(file: File, confirmed: boolean): Promise<{ id: string; name: string; point_count: number }> {
  const { data } = await http.post('/resources/trajectory', exchangeUpload(file, {confirmed}))
  return data
}

export interface PcdIndexReport {
  dataset: string
  x_resolution: number
  y_resolution: number
  counts: Record<'matched' | 'missing' | 'conflict', number>
  tiles: { filename: string; index: [number, number]; status: 'matched' | 'missing' | 'conflict' }[]
}

export async function importPcdIndex(file: File, dataset: string, confirmed: boolean): Promise<PcdIndexReport> {
  const { data } = await http.post('/resources/pcd-meta', exchangeUpload(file, {dataset, confirmed}))
  return data
}

export async function readPcdIndex(dataset: string): Promise<PcdIndexReport> {
  const { data } = await http.get(`/resources/pcd-meta/${encodeURIComponent(dataset)}`)
  return data
}

export async function downloadMapConfig(visibleLayers: Record<string, boolean>, gridZoom: number | null, meshIds: boolean) {
  const { data } = await http.post('/resources/map-config', { visible_layers: visibleLayers, grid_zoom: gridZoom, mesh_ids: meshIds })
  downloadBlob(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}), 'map-config.json')
}

export interface SelectionGeometry {
  revision: number
  points: { id: number; coords: MapPosition }[]
  shapes: { kind: 'polygon' | 'area'; id: number; attrs: Record<string, string>; paths: number[][] }[]
}

interface SelectionCommandResult {
  revision: number
  message: string
  history: string | null
  target?: { kind: 'line' | 'point' | 'polygon' | 'area' | 'lanelet'; id: number }
  report?: CenterlineReport
}

export async function getSelectionGeometry(): Promise<SelectionGeometry> {
  const { data } = await http.get('/selection-geometry')
  return data
}

export async function getAvailableSelectionCommands(selection: { kind: string; id: number }[]):
  Promise<{ revision: number; commands: string[] }> {
  const { data } = await http.post('/selection-commands/available', { selection })
  return data
}

export async function executeSelectionCommand(
  selection: { kind: string; id: number }[],
  command: string,
  options: Record<string, string | number>,
  revision: number,
): Promise<SelectionCommandResult> {
  const { data } = await http.post('/selection-commands', { selection, command, options, revision })
  return data
}

export async function restoreSelectionCommand(
  token: string, direction: 'undo' | 'redo', revision: number,
): Promise<Pick<SelectionCommandResult, 'revision' | 'target'>> {
  const { data } = await http.put(`/selection-commands/history/${token}`, { revision, direction })
  return data
}

export async function getGeometryRevision(): Promise<number> {
  const { data } = await http.get('/geometry-revision')
  return data.revision
}
