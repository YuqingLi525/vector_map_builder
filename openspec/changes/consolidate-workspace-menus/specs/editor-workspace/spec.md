## ADDED Requirements

### Requirement: 双行紧凑顶栏

工作区 SHALL 在第一行提供 File、Edit、Check、Help、Setting 下拉菜单，在第二行以小型按钮呈现 Tools。2D／3D SHALL 共用一个显示当前模式的下拉按钮。

#### Scenario: 在窄窗口切换视图

- **WHEN** 用户缩窄窗口并通过 Tools 切换 2D／3D
- **THEN** 两行按钮仍可滚动访问，视图保留选择、观察中心和图层显隐

### Requirement: Tools 控制点云和参考层

Tools SHALL 提供点云显隐、大小、强度上下限、Gamma 和透明度，并在点云属性支持时开放地面筛选和 RGBA。瓦片 SHALL 提供网格显隐、可用等级和 Mesh ID。卫星和地图底图使用独立的显隐开关。

#### Scenario: 地面筛选和颜色独立工作

- **WHEN** 用户将具备分类映射与 RGBA 的点云筛选到地面并切换 RGBA
- **THEN** 颜色更新并保持地面筛选

#### Scenario: 管理瓦片和底图

- **WHEN** 用户调整网格等级并开启 Mesh ID，再切换一个底图
- **THEN** 画布更新瓦片与 ID，另一个底图的显隐保持

### Requirement: 方形绘制工具和选中详情

左侧 SHALL 提供进入选择、折线、曲线以及制图要素创建的方形按钮。右侧 SHALL 随选择显示道路构成点、Lanelet 边界与车道关系，或交通对象及关联车道。适用对象 SHALL 可使用既有 Smooth、方向反转及校验定位。

#### Scenario: 定位边界构成点

- **WHEN** 用户选中道路边界并点击右侧的一个点
- **THEN** 画布高亮该点，用户可继续查看边界或进入 Smooth

#### Scenario: 定位车道问题

- **WHEN** 用户选中 Lanelet 或点击关联车道的校验问题
- **THEN** 画布高亮车道，右侧显示边界、属性和车道关系

### Requirement: 菜单可用键盘操作

用户 SHALL 能通过键盘进入菜单、移动焦点、执行适用命令和退出菜单。快捷键说明 SHALL 与实际启用的命令一致。文本输入和现有绘制交互 SHALL 继续使用各自的键盘操作。

#### Scenario: 键盘打开和退出菜单

- **WHEN** 用户以键盘打开菜单、移动到一个命令后按 Escape
- **THEN** 菜单关闭并将焦点还给顶栏触发项，当前地图和画布选中状态保持

#### Scenario: 文本输入使用撤销键

- **WHEN** 用户在属性输入框或菜单内文件表单使用撤销快捷键
- **THEN** 快捷键由文本输入处理，地图编辑历史保持原状态
