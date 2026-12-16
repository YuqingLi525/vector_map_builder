## Why

当前 Lanelet Editor 将点云、编辑操作和要素信息集中在侧边标签页，点云转换只向 Potree 输出位置和颜色，已有方向箭头也无法表示带实际尺寸的路面导向标线。需要在现有 3D 编辑器中提供更直接的操作布局，并保留制图所需的原始点云属性和矢量几何。

## What Changes

- 参考 Sutian Map 的工作区分区，在顶部放全局操作，在左侧放图层和绘制工具，在右侧显示当前选中对象的详细信息或点云显示设置。中央保留 Potree 3D 画布。
- 在浏览器实时调整点大小和反射强度显示范围。通过现有 PCD → LAS → Potree 流程支持 XYZI、XYZIL、XYZILRGBA，使用 L 区分地面和非地面，保留 RGBA 原色；已有 XYZRGB 点云继续可用。
- 参考 Sutian Map 的路面导向箭头和四角矩形包络。在 3D 场景创建和编辑箭头方向、包络长度与宽度，并区分真实的路面标线和车道方向提示。
- 沿用 Lanelet Editor 的 Vue、Potree、FastAPI 和 Lanelet2 架构，以及现有地图 JSON 和 OSM 工作流。本期范围包含路面导向箭头及其包络，Sutian GeoJSON/JSON 文件交换留在本变更范围之外。

## Capabilities

### New Capabilities

- `editor-workspace` — 顶部操作、左侧图层和工具、中央画布、右侧详细信息。
- `pointcloud-display` — 点云属性转换、点大小、反射强度显示、地面分类及颜色。
- `vector-directional-markings` — 方向提示、路面导向箭头和可编辑的实际尺寸包络。

### Modified Capabilities

## Impact

前端影响工作区、点云材质、矢量选择及绘制。后端影响点云字段保真、Potree 转换产物和路面标线的 Lanelet2 存储与接口。现有地图 JSON、OSM 和已转换点云应继续加载。新点云属性需要从原始 PCD 转换，历史 Potree 产物中缺失的字段无法恢复。
