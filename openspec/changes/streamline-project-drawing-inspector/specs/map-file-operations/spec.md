## MODIFIED Requirements

### Requirement: File 菜单集中工作地图和交换文件

系统 SHALL 在 `File` 下提供打开工作地图、保存工作地图、导入 PCD、导入 Lanelet2 地图、导入 OpenDRIVE 地图、导入轨迹、导入 PCD Map Meta、导出 Lanelet2、导出 OpenDRIVE 和导出地图配置。工作地图沿用现有 JSON。PCD 导入 SHALL 打开独立的上传和转换进度界面，转换成功的资源进入项目入口可用的缓存列表。项目入口 SHALL 提供相同的上传能力。地图导出 SHALL 复用现有格式预检、确认及报告。

#### Scenario: 从 File 导入 PCD 和导出地图

- **WHEN** 用户通过浏览器选择支持的 PCD 并等待转换完成，再选择一个地图导出格式
- **THEN** 新转换的资源在项目入口可用于绑定，绘制项目维持已有绑定，所选地图导出格式进入对应的预检和下载流程
