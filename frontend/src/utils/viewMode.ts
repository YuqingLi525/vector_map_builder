export type ViewMode = '2D' | '3D'

interface ViewVector {
  copy: (source: ViewVector) => ViewVector
  addScaledVector: (direction: ViewVector, scale: number) => ViewVector
}

interface ViewViewer {
  scene: { view: {
    position: ViewVector
    direction: ViewVector
    yaw: number
    pitch: number
    radius: number
    getPivot: () => ViewVector
  } }
  orbitControls: { rotationSpeed: number; stop: () => void }
  setCameraMode: (mode: number) => void
}

export function createViewModeController(viewer: ViewViewer, cameraMode: {
  ORTHOGRAPHIC: number; PERSPECTIVE: number
}) {
  let perspective: { yaw: number; pitch: number; rotationSpeed: number } | null = null
  return (mode: ViewMode) => {
    if ((mode === '2D') === (perspective !== null)) return
    const view = viewer.scene.view
    const center = view.getPivot()
    const radius = view.radius
    viewer.orbitControls.stop()
    if (mode === '2D') {
      perspective = { yaw: view.yaw, pitch: view.pitch, rotationSpeed: viewer.orbitControls.rotationSpeed }
      viewer.orbitControls.rotationSpeed = 0
      viewer.setCameraMode(cameraMode.ORTHOGRAPHIC)
      view.yaw = 0
      view.pitch = -Math.PI / 2
    } else if (perspective) {
      viewer.orbitControls.rotationSpeed = perspective.rotationSpeed
      viewer.setCameraMode(cameraMode.PERSPECTIVE)
      view.yaw = perspective.yaw
      view.pitch = perspective.pitch
      perspective = null
    }
    view.radius = radius
    view.position.copy(center).addScaledVector(view.direction, -radius)
  }
}
