## Why

Lanelet Editor 已能绘制基本 LineString 和 Lanelet 并导出 OSM，但完整制图还需要道路分组和路口拓扑、交通管控、参考图层及可复核的边界修形。同一版地图还需要面向 Lanelet2 与 OpenDRIVE 两种下游格式交付。

## What Changes

- 建立可编辑的道路要素与关系。包括道路边界、车道边界、车道、道路组、路口、停止线、车道标识、交通灯、交通标志、障碍物、杆件、人行横道、停车区、禁停区和道路限速。保留边界兼具两种角色的能力。
- 按已核对的 Sutian MapTool 图层清单提供元素层、底图层和辅助层，包含按高程分层的反射率底图、POS 点、地图底图、卫星影像和瓦片网格。沿用 2D 正俯视和 3D 视图，保留同一地图和图层状态。
- 支持从画布或列表选中道路或车道边界，预览和确认 Smooth，支持取消及撤销重做，并保留共享端点和引用关系。
- 同一地图可选择导出 Lanelet2 `.osm` 或 ASAM OpenDRIVE `.xodr`，暂定 OpenDRIVE 1.7.0 作为实现基线。导出前显示原生映射、扩展、近似及阻断项。

## Capabilities

### New Capabilities

- `hd-map-features` — 制图要素、关系、交通规则和地图持久化。
- `map-reference-layers` — Sutian 参考图层、地理对齐与 2D／3D 的图层状态。
- `boundary-smoothing` — 边界选择、预览、约束平滑和撤销重做。
- `map-export-formats` — Lanelet2 / OpenDRIVE 的语义映射、导出检查与下载。

### Modified Capabilities

## Impact

依赖 `improve-lanelet-editor-workspace` 提供的工作区、点云显示和导向箭头能力。基础仍是 Vue、Potree、FastAPI 和 Lanelet2。新增影响涉及前端图层树和几何编辑、地图场景投影、后端要素关系与快照、导出 API。旧地图 JSON、现有 OSM 导入和未指定格式时的 OSM 导出保持兼容。本期边界为 Sutian MapTool 可用制图图层及已列出的新增要素，Sutian 文件交换、OpenDRIVE 导入和外部任务系统仍在范围之外。
