## Why

现有顶栏把保存、加载、导出、编辑历史和视图开关并排展示，文件上传又分布在左侧。将全局命令集中到菜单栏和工具栏后，制图人员能在固定位置找到操作，画布也能保留更多可用空间。

## What Changes

- 顶部第一行为 File、Edit、Check、Help、Setting 下拉菜单。第二行 Tools 集中 2D／3D、点云及参考层。左侧为方形绘制工具，右侧按选中对象展示详情。
- `File` 集中点云、Lanelet2、OpenDRIVE、轨迹和 PCD Map Meta 导入，以及工作地图打开／保存、Lanelet2／OpenDRIVE 导出和地图配置下载。
- 复用现有点云转换、地图持久化和导出预检，为浏览器地图上传、轨迹参考层和 PCD 分块索引补齐可完成的导入流程。OpenDRIVE 导入到现有 Lanelet2 编辑模型。
- 将编辑历史、校验、常用工具、帮助和设置归到对应菜单。菜单命令与现有面板共用同一操作和状态。

## Capabilities

### New Capabilities

- `map-file-operations` — 浏览器文件导入、地图替换预检、轨迹及分块索引挂接、地图配置导出。

### Modified Capabilities

- `editor-workspace` — 增补双行顶栏、绘制按钮、选中对象详情及命令状态。

## Impact

调整 Vue 顶栏和工作区操作入口，沿用 Potree、FastAPI 和 Lanelet2。新增文件导入和配置下载接口，继续支持现有工作地图 JSON、服务器路径 OSM 导入接口、点云转换入口和默认 OSM 导出调用。本变更建立在已完成的 `improve-lanelet-editor-workspace` 与 `extend-hd-map-editing-and-export` 之上，并纳入上次范围之外的 OpenDRIVE 导入。
