import { getReferenceTiles, getReferenceVectors, type MapPosition } from '../api'

export type ReferenceKind = 'map' | 'satellite' | 'reflectivity' | 'pos' | 'grid' | 'tags' | 'trajectory'
export interface ReferenceLayer {
  id: string
  kind: ReferenceKind
  name: string
  state: 'ready' | 'unavailable'
  reason?: string
  attribution?: string
  zoom?: number
  adjustableZoom?: boolean
}

interface LayerState {
  source: ReferenceLayer
  group: any
  generation: number
  viewportKey: string
  visible: boolean
}

export class ReferenceLayerScene {
  private layers = new Map<string, LayerState>()
  private lastUpdate = 0
  private gridZoom: number | null = null
  private showMeshIds = false

  private readonly trajectoryScene: any

  constructor(private viewer: any, private THREE: any, private setStatus: (id: string, reason: string) => void) {
    this.trajectoryScene = new THREE.Scene()
    viewer.addEventListener('render.pass.perspective_overlay', this.renderTrajectories)
  }

  private renderTrajectories = () => {
    if (this.trajectoryScene.children.length) {
      this.viewer.renderer.render(this.trajectoryScene, this.viewer.scene.getActiveCamera())
    }
  }

  configureGrid(zoom: number | null, showMeshIds: boolean) {
    this.gridZoom = zoom
    this.showMeshIds = showMeshIds
    for (const layer of this.layers.values()) {
      if (layer.source.kind === 'grid') layer.viewportKey = ''
    }
    this.update(true)
  }

  setVisible(source: ReferenceLayer, visible: boolean) {
    const previous = this.layers.get(source.id)
    if (!visible || source.state !== 'ready') {
      if (previous) {
        previous.visible = false
        previous.generation++
        this.clear(previous)
        this.layers.delete(source.id)
      }
      this.setStatus(source.id, '')
      return
    }
    if (previous?.visible) return
    const group = new this.THREE.Group()
    const scene = source.kind === 'trajectory' ? this.trajectoryScene : this.viewer.scene.scene
    scene.add(group)
    const layer = { source, group, generation: 0, viewportKey: '', visible: true }
    this.layers.set(source.id, layer)
    if (source.kind === 'pos' || source.kind === 'tags' || source.kind === 'trajectory') void this.renderVectors(layer)
    else this.update(true)
  }

  update(force = false) {
    const now = performance.now()
    if (!force && now - this.lastUpdate < 300) return
    this.lastUpdate = now
    const view = this.viewer.scene.view
    const center = view.getPivot()
    const radius = Math.max(view.radius, 5) * 2
    const step = radius / 6
    const key = [Math.round(center.x / step), Math.round(center.y / step), Math.round(Math.log(radius) * 6)].join(':')
    for (const layer of this.layers.values()) {
      if (layer.source.kind === 'pos' || layer.source.kind === 'tags' || layer.source.kind === 'trajectory' ||
        layer.viewportKey === key) continue
      layer.viewportKey = key
      void this.renderTiles(layer, [center.x - radius, center.y - radius, center.x + radius, center.y + radius])
    }
  }

  dispose() {
    this.viewer.removeEventListener('render.pass.perspective_overlay', this.renderTrajectories)
    for (const layer of this.layers.values()) {
      layer.visible = false
      layer.generation++
      this.clear(layer)
    }
    this.layers.clear()
  }

  private clear(layer: LayerState) {
    this.clearContents(layer.group)
    layer.group.parent?.remove(layer.group)
  }

  private clearContents(group: any) {
    for (const object of [...group.children]) {
      group.remove(object)
      object.geometry?.dispose()
      object.material?.map?.dispose()
      object.material?.dispose()
    }
  }

  private geometry(points: MapPosition[]) {
    return new this.THREE.BufferGeometry().setFromPoints(points.map(point => new this.THREE.Vector3(...point)))
  }

  private vectorPath(points: MapPosition[], color: number, closed: boolean) {
    const material = new this.THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.85, depthTest: false })
    const shape = closed ? new this.THREE.LineLoop(this.geometry(points), material) : new this.THREE.Line(this.geometry(points), material)
    shape.renderOrder = closed ? 40 : 60
    return shape
  }

  private async tileMesh(points: MapPosition[], url: string, layer: ReferenceLayer) {
    const texture = await new this.THREE.TextureLoader().loadAsync(url)
    const geometry = this.geometry(points)
    geometry.setAttribute('uv', new this.THREE.Float32BufferAttribute([0, 1, 1, 1, 1, 0, 0, 0], 2))
    geometry.setIndex([0, 1, 2, 0, 2, 3])
    const material = new this.THREE.MeshBasicMaterial({ map: texture, side: this.THREE.DoubleSide, depthWrite: false })
    const mesh = new this.THREE.Mesh(geometry, material)
    mesh.renderOrder = layer.kind === 'map' ? -60 : layer.kind === 'satellite' ? -50 : -40
    return mesh
  }

  private async renderTiles(layer: LayerState, viewport: [number, number, number, number]) {
    const version = ++layer.generation
    try {
      const isGrid = layer.source.kind === 'grid'
      const zoom = isGrid && layer.source.adjustableZoom ? this.gridZoom ?? undefined : undefined
      const result = await getReferenceTiles(layer.source.id, viewport, zoom)
      if (!layer.visible || version !== layer.generation) return
      const objects = await Promise.allSettled(result.tiles.map(async tile => tile.url
        ? await this.tileMesh(tile.coords, tile.url, layer.source)
        : this.vectorPath(tile.coords, 0x65c5cf, true)))
      const success = objects.filter(object => object.status === 'fulfilled')
      const group = new this.THREE.Group()
      for (const object of success) group.add(object.value)
      if (!layer.visible || version !== layer.generation) {
        this.clearContents(group)
        return
      }
      this.clearContents(layer.group)
      for (const mesh of [...group.children]) layer.group.add(mesh)
      if (isGrid && this.showMeshIds) {
        for (const tile of result.tiles) {
          const [a, b, c] = tile.coords
          const sprite = this.label(tile.id, [(a[0] + c[0]) / 2, (a[1] + c[1]) / 2, (a[2] + c[2]) / 2])
          if (sprite) {
            const tileWidth = Math.hypot(b[0] - a[0], b[1] - a[1])
            sprite.scale.multiplyScalar(Math.min(1, tileWidth / 24))
            layer.group.add(sprite)
          }
        }
      }
      const failed = objects.length - success.length
      const reason = failed > 0 ? `${failed} 块瓦片无法加载` : result.reason
      this.setStatus(layer.source.id, reason)
    } catch (error) {
      if (layer.visible && version === layer.generation) {
        this.clearContents(layer.group)
        this.setStatus(layer.source.id, error instanceof Error ? error.message : '瓦片加载失败')
      }
    }
  }

  private label(text: string, position: MapPosition) {
    const canvas = document.createElement('canvas')
    canvas.width = 512
    canvas.height = 48
    const context = canvas.getContext('2d')
    if (!context) return null
    context.font = '24px sans-serif'
    const width = Math.min(context.measureText(text).width + 18, 512)
    context.fillStyle = 'rgba(10,22,26,0.9)'
    context.fillRect(0, 0, width, 38)
    context.fillStyle = '#f7dfa1'
    context.fillText(text, 9, 27, 494)
    const texture = new this.THREE.CanvasTexture(canvas)
    const material = new this.THREE.SpriteMaterial({ map: texture, depthTest: false, depthWrite: false })
    const sprite = new this.THREE.Sprite(material)
    sprite.position.set(...position)
    sprite.center.set(0, 0.5)
    sprite.scale.set(9, 0.84, 1)
    sprite.renderOrder = 90
    return sprite
  }

  private async renderVectors(layer: LayerState) {
    const version = ++layer.generation
    try {
      const result = await getReferenceVectors(layer.source.id)
      if (!layer.visible || version !== layer.generation) return
      const color = layer.source.kind === 'trajectory' ? 0x59d9ff : layer.source.kind === 'pos' ? 0x32dfc3 : 0xf7dfa1
      if (result.points.length) {
        const markers = new this.THREE.Points(
          this.geometry(result.points.map(point => point.position)),
          new this.THREE.PointsMaterial({ color, size: 5, sizeAttenuation: false, depthTest: false, depthWrite: false }),
        )
        markers.renderOrder = 70
        layer.group.add(markers)
      }
      for (const path of result.paths) layer.group.add(this.vectorPath(path, color, false))
      for (const point of result.points) {
        if (!point.text) continue
        const sprite = this.label(point.text, point.position)
        if (sprite) layer.group.add(sprite)
      }
      this.setStatus(layer.source.id, result.points.length || result.paths.length ? '' : '没有可显示的参考数据')
    } catch (error) {
      if (layer.visible && version === layer.generation) this.setStatus(layer.source.id, error instanceof Error ? error.message : '参考数据加载失败')
    }
  }
}
