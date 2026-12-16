## Why

当前左栏同时容纳多列工具按钮、属性表单、要素列表和点云资源。绘制时需要在两侧查找参数，左栏也占用了可用的画布宽度。将左栏收窄为一列图标，在右侧集中查看和调整当前工作内容。

## What Changes

- 左侧只显示一列方形图标，用来选择、绘制和进入要素创建。小窗口通过纵向滚动访问工具。
- 将原左侧的绘制参数、类型、要素列表、创建和编辑表单移到右侧。右侧优先显示当前选中对象或操作所需的内容。
- 将图层管理、点云列表、文件管理和项目坐标表单移到右侧，分别复用 `Setting`、`File` 等已有入口。顶部菜单和第二行的 2D／3D、点云及底图快捷控制继续使用当前布局。

## Capabilities

### New Capabilities

### Modified Capabilities

- `editor-workspace` — 左侧单列绘制图标，右侧承载工具参数、要素列表、属性和资源面板。
- `map-file-operations` — 将 File 打开后的点云工作区及后续轨迹查看入口指向右侧。

## Impact

调整 `MapView.vue` 的布局和状态路由，移动并复用现有表单、图层目录和详情组件。沿用 Vue、Potree、地图模型和 API。本变更以 `improve-lanelet-editor-workspace` 与 `consolidate-workspace-menus` 已实现的工作区为基础，后续文件交换能力按原提案排期。
