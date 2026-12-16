## Why

绘制页目前从 3D 打开，高程要输入数值，创建 Lanelet 需要在表单中重新选两条边界。让常用绘制动作跟随画布选择，可以减少视图切换和重复选线。

## What Changes

- 项目绘制页默认进入 2D 俯视，顶部保留 3D 和适配视角。
- 点云过滤增加高程双滑块，拖动即时更新，旁边显示上下限并支持精确输入和重置。
- 第二排增加「测量」按钮，拾取两点或连续多点，显示每段及总水平距离。
- 左侧在线段后新增「绘制多边形」。逐点绘制并闭合后，从右侧选择路口、人行横道、停车区或禁停区，再填写属性和保存。
- 右侧根据选择的要素显示可用动作。两条边界可直接预览并创建 Lanelet，单选沿用定位和属性编辑，多选车道可预填道路组表单。

## Capabilities

### New Capabilities

- `map-drawing-interactions` 涵盖默认视图、高程滑块、测量、区域绘制和按选择提供的快捷动作。

### Modified Capabilities

## Impact

- 在现有 Vue、Potree 与 Lanelet2 工作区上扩展工具栏、点云过滤、拾取和要素详情。
- 创建 Lanelet 沿用已有边界引用，支持预览和检验方向。区域图形沿用现有带类型的要素、保存流程和格式兼容性规则。

## Reference

参考 Web.Auto 的多选和动作随选中对象变化的工作流。 [Web.Auto Vector Map Builder 画面构成](https://docs.web.auto/user-manuals/vector-map-builder/screen-layout)
