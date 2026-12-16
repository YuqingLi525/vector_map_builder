## Context

目标工程是 Lanelet Editor。现有 Vue 3 / Element Plus 工作区通过 `MapView.vue` 管理 Potree Viewer、`DrawingManager` 和各编辑面板，FastAPI 的 `main.py` 提供点云和地图接口，`lanelet2_service.py` 持有地图。Potree 1.8.2 前端与 PotreeConverter 2.1.3 的分块产物构成点云链路。当前转换器将强度写入 LAS 的 16 位强度字段，对浮点值按 `[0, 1]` 假设处理，而后续 `--attributes POSITION RGB` 又把强度排除。L 和 RGBA 没有完整的处理路径。

Sutian 的恢复源码中，`views/home/index.vue` 组合顶部工具、左侧图层和右侧属性面板。其 `100001/result/road_mark.geojson` 样本用首尾闭合的四角 Polygon 存储导向标线包络，`directional_arrow` 的 `content` 单独记录转向含义。`common/extend/StyleBuilder.ts` 对 LineString 绘制的方向箭头属于另一类显示。这两种用途在 Lanelet Editor 中也分别处理。

## Goals / Non-Goals

**Goals**

- 保留 Potree 场景、Lanelet2 服务、FastAPI API 和现有地图的工作坐标。
- 在一条完整链路上验证原始字段、Potree 分块、浏览器显示和地图保存的兼容性。

**Non-Goals**

- 迁移 Sutian 的 Web 框架、任务服务、完整要素模型或 GeoJSON/JSON 文件协议。
- 扩展到 PCD `ascii`、`binary_compressed`、自动地面分割或新的地图格式。

## Decisions

### 工作区由现有 MapView 组合

`MapView.vue` 继续持有一个 Viewer 和 `DrawingManager`，拆出顶部操作栏、左侧图层和绘制入口、右侧详情与显示设置组件。复用现有面板和 API，并以带对象类型的 ID 传递选择事件，避免不同图层的相同 ID 串联。统一图层可见性和对象选择的状态入口。隐藏选中对象、删除对象或加载新地图时清理无效高亮与详情。

顶部沿用保存、加载、导出、撤销、重做和视图操作。左侧管理点云底图、矢量图层和当前绘制工具。右侧按对象类型显示属性、坐标、关联及校验结果。点云显示设置对当前数据集生效。与更换渲染器或迁移整套 Sutian 页面相比，保留单一 Viewer 能复用坐标变换、拾取和现有地图编辑行为。

### 按 PCD 字段传递点云属性

根据 PCD 的 `FIELDS/SIZE/TYPE/COUNT` 识别位置、`intensity`、`label`、`rgb` 和 `rgba`，保留填充字段对齐规则。点类型名仅用于说明组合。打包颜色按实际字节顺序分离各通道，并对支持的独立通道布局显式验证类型和长度。优先在 LAS Extra Bytes 中保留源强度、原始标签与 alpha，RGB 沿用 LAS 颜色字段。为 PotreeConverter 生成与输入一致的属性配置，再用已生成的节点回读验证所需属性、数据类型和范围。若固定版本对所需 Extra Bytes 支持不全，优先在现有转换器的属性读取及 Potree 解码边界做针对性调整。单纯使用 LAS 标准 intensity/classification 字段会丢失浮点数值或源标签，RGBA 的 A 也没有对应标准通道。

| 输入 | 保留属性 | 可用显示 |
|---|---|---|
| XYZI | XYZ、I | 点大小、强度 |
| XYZIL | XYZ、I、L | 点大小、强度、地面分类 |
| XYZILRGBA | XYZ、I、L、R、G、B、A | 点大小、强度、地面分类、原色 |
| 既有 XYZRGB | XYZ、RGB | 点大小、原色 |

让前端从转换产物声明读取属性能力、强度数值域以及标签命中信息，旧产物通过已有 Potree metadata 推断 RGB 等能力。显示默认强度范围来自当前文件的有效值。Potree 材质调整点径和强度映射。L 的实际取值由已确认的数据配置或用户给定，转成显示层的地面、非地面与未知类别，保留原始标签。对标签的显隐和 RGBA 原色在对应渲染层处理。按能力启用控件，在数据集切换时重新应用有效范围与配置。

自动转换、手动转换和命令行入口共用属性契约。以源版本和转换能力标识判断缓存是否满足，明确呈现历史产物缺少属性的情况。在临时目录生成并验证 `metadata.json`、`hierarchy.bin`、`octree.bin` 后发布，失败时保留此前可用结果。沿用 HTTP Range 读取，Compose 路径需验证 `206`。已有本机预览曾采用 Nginx 直接读取只读点云目录避免上游把分块请求变成整文件响应。

### 用原生地图几何保存导向标线

在当前绘制交互中，让用户拾取中心和朝向，预览箭头及其四角矩形，通过右侧表单校正尺寸和属性。长度沿朝向，宽度沿水平法向，均以地图局部米制坐标计算。包络保留地表附近的 3D 高程，车道提示箭头继续由 Lanelet 的方向派生。

在 Lanelet2 地图内用带标线类型的 Area 及闭合外环表达包络。导向组合与朝向作为专用属性，中心及尺寸从包络几何读取，避免两份几何状态逐渐偏离。FastAPI 增补标线创建、查询、更新和删除操作，必要时将新要素纳入现有历史和重载流程。通过现有 JSON 保存加载及 Lanelet2 OSM 读写保存该几何；JSON 的新增要素集合缺省为空。和仅保存前端叠加层或另外存放 Sutian 文件相比，此方式把几何与地图坐标基准放在同一个文档中。Area 的写入、读取和高度精度以目标 Python 绑定的往返样例为准。

## Risks / Trade-offs

- 转换器可能保留了 Extra Bytes 的声明却没有正确输出值。使用含大于 1 的小数强度、不同标签、不同 alpha 和通道值的微型 PCD 对 Potree 节点做回读断言。
- L 的数值约定可能随数据源变化。默认保留全部点，映射配置应拒绝地面与非地面标签重叠。
- 点云遮挡或重叠会影响标线选择。复用已有点云拾取、标注置顶与高亮行为，并以实际长度和宽度验收，避免把屏幕线宽当作地图米制宽度。
- Lanelet2 可保存自定义制图属性，下游可解释的交通规则取决于消费者。验收验证标线在 Lanelet Editor 中经标准 OSM 读写后的几何和属性保真。

## Migration Plan

先在隔离目录验证现有 XYZRGB Potree 数据和旧地图能直接加载，再验证三种新 PCD 的重新转换与标线地图的双格式往返。历史数据无需批量重建；需要新属性的历史点云从保留的原始 PCD 重新生成。发布前保留既有 JSON、OSM 和 Potree 产物，回退使用发布前的镜像和数据版本。
