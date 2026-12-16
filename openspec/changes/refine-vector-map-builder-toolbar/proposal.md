## Why

常用视图操作目前藏在下拉菜单，点云原色也有重复入口。将常用操作放在第二排，并以白底和蓝色选中态统一工作区，让当前视图与工具状态一眼可辨。

## What Changes

- 工作区标题、浏览器标签和 Help → 关于统一显示 **Vector Map Builder**。视觉配色参考 TIER IV 的白底与蓝色选中态。
- 第二排提供独立的 2D、3D、适配视角、显示点云、吸附和撤销方形按钮。
- 「点云属性」下拉切换 RGBA、强度或高程，选择强度时可调整现有强度范围。移除独立 RGB／RGBA 入口。
- 「点云过滤」下拉提供点大小、透明度、高程范围及 Gamma，并保留已有地面／非地面筛选。
- 瓦片和地图辅助层在第二排继续可用。左侧保持单列绘制图标，右侧继续显示要素详情和资源。

## Capabilities

### New Capabilities

### Modified Capabilities

- `editor-workspace` — 产品显示名、浅色工作区和第二排工具入口。
- `pointcloud-display` — 点云显示模式及可与地面筛选叠加的高程范围过滤。

## Impact

涉及前端标题、工作区样式、`WorkspaceToolbar`、`WorkspaceTools`、`PointCloudInspector`、`MapView` 及 Potree 过滤适配。沿用现有地图 API、文件格式和绘图历史。
