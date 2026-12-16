## MODIFIED Requirements

### Requirement: File 菜单集中工作地图和交换文件

系统 SHALL 在 `File` 下提供打开工作地图、保存工作地图、导入 PCD、导入 Lanelet2 地图、导入 OpenDRIVE 地图、导入轨迹、导入 PCD Map Meta、导出 Lanelet2、导出 OpenDRIVE 和导出地图配置。工作地图沿用现有 JSON。PCD 导入 SHALL 在右侧点云工作区显示现有转换进度和结果，地图导出 SHALL 复用现有格式预检、确认及报告。

#### Scenario: 从 File 导入 PCD 和导出地图

- **WHEN** 用户通过浏览器选择支持的 PCD 并等待转换完成，再选择一个地图导出格式
- **THEN** 同一份点云资源可从右侧加载，所选地图格式进入对应的现有预检和下载流程

### Requirement: 轨迹作为独立参考图层导入

系统 SHALL 支持带 `x,y,z` 表头的 CSV，用户须明确确认轨迹采用当前项目的局部米制坐标。存在 `timestamp` 时须保留该字段，并按文件记录顺序连接轨迹点。导入结果 SHALL 在右侧图层面板提供独立名称和显隐状态，在 2D／3D 中与已配准地图按同一局部坐标显示。

#### Scenario: 载入工区轨迹

- **WHEN** 用户导入合法 CSV 并确认坐标基准
- **THEN** 右侧出现独立只读轨迹图层，用户关闭该图层时，现有点云、POS 和矢量编辑保持可用

#### Scenario: 坐标无法配准

- **WHEN** CSV 含无效坐标记录，或者用户无法确认轨迹坐标基准
- **THEN** 系统显示对应原因，现有轨迹和地图状态保持原值
