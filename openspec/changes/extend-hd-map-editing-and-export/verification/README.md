# 验收数据与结果

`fixture.json` 是局部 UTM 验收地图，原点为 WGS84 23°N、114°E。入口参考线从 `(0, 3.5)` 到 `(20, 3.5)`，两条车道各宽 3.5 m，共用一条承担道路和车道角色的边界。地图含显式允许与禁止的路口连接、机动车信号灯与停止线、行人信号与人行横道、停车与禁停区域。入口道路限速 60 km/h，一条车道在 5–12 m 区间限速 40 km/h。

`fixture.osm` 和 `fixture.xodr` 由同一编辑修订生成；相邻的 `.report.json` 保留源 ID、输出 ID、方向、范围、扩展信息和附带记录。Lanelet2 使用 1.2.3 原生绑定读回共享节点、路由、灯控、停止线与限速。ASAM OpenDRIVE 1.7.0 XSD 固定为 esmini 公开 schema 树 `082fb7107ba42b22aa00a792a1eeb0c6840bfe1f`。独立读取采用 `opendrive2lanelet 1.2.1`，XML 验证采用 `lxml 6.2.1`，坐标原点由 PROJ `invproj` 反算。使用 `check_opendrive.py fixture.xodr /path/to/opendrive_17_core.xsd` 重跑 OpenDRIVE 核对。

已在隔离 Compose 和无窗口 Chromium 检查旧地图加载、道路边界双角色、2D／3D 共享点选、两层反射率、地图与卫星瓦片、POS、网格和标签覆盖、Smooth 确认及撤销，并下载同一修订的两份地图和报告。覆盖图层使用合成瓦片，生产数据的配准须使用项目配置和自己的控制点复核。

## 参考图层配置

在数据目录创建 `reference-layers.json`，将本地素材放入 `reference/`。配置中的 `frame` 必须显式确认，并与编辑项目的 `lat`、`lon`、`alt` 和 UTM 投影吻合。这里用 EPSG:3857 的 XYZ 瓦片，`bounds` 按 WGS84 的西、南、东、北顺序填写。可以配置多个 `reflectivity` 源，每个使用独立 ID、高程和可选瓦片索引。索引允许 `x_y` 列表或按高程分组的列表，分组通过 `index_level` 选取。瓦片需要可显示的来源署名及 CORS，带凭据的服务可由部署环境代理后作为项目本地瓦片接入。

```json
{
  "frame": {"confirmed": true, "projector": "utm", "lat": 23, "lon": 114, "alt": 0},
  "layers": [
    {
      "id": "satellite", "kind": "satellite", "name": "卫星影像",
      "crs": "EPSG:3857", "zoom": 20, "elevation": 0,
      "bounds": [113.999, 22.999, 114.001, 23.001],
      "template": "/api/reference-files/satellite/{z}/{x}/{y}.png",
      "attribution": "项目授权影像"
    },
    {"id": "pos", "kind": "pos", "name": "POS 轨迹点", "crs": "EPSG:4326", "data": "pos.json"}
  ]
}
```

其它瓦片类型使用 `map`、`reflectivity` 或 `grid`，网格只使用覆盖范围与层级。POS 文件为对象数组，字段包含 `id`、`lon`、`lat` 和 `alt`。标签使用 `kind: "tags"` 和 WGS84 JSON 文件，字段为 `featureFlagId`、`geom` 和 `describe`，几何支持点、线和多边形。
