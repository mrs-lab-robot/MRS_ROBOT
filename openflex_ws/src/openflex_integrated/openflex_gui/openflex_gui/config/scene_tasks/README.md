# 环境与任务 YAML

本目录将“环境”与“任务”分开管理：环境 YAML 描述一个可切换的场景配置，由多个 USD 组件及其默认位姿组成；任务 YAML 选择一个环境，并提供示教文本、目标组件和采集相机提示。

新增或修改配置后，在 GUI 的“环境与任务配置”页面点击“刷新 YAML 配置”。配置通过校验后，选择环境和对应任务，再点击“加载配置到当前 Isaac Sim”；仿真需要先启动，Stage 中的组件通过 REST API 动态导入。启动 Stage 只保留机器人共享的地面和灯光；每个环境的背景与任务物体都必须列在该环境 YAML 中。切换环境时，会卸载上一个环境的全部 `MRS_` 组件，再导入新环境；机器人、传感器、地面和灯光保留。重复加载同一环境会更新已有组件的位置。

环境配置放在 `environments/<id>.yaml`，任务配置放在 `tasks/<id>.yaml`。文件名必须与 `id` 一致，`schema_version` 当前为 `1`。`assets` 中的 `asset` 通常是相对于 MRS_ROBOT_sim 根目录的路径；Arena 上游资源可使用 `https://omniverse-content-staging.s3-us-west-2.amazonaws.com/Assets/Isaac/6.0/Isaac/IsaacLab/Arena/` 下的 `.usd` / `.usda` URL，加载前会执行 HEAD 可达性检查。`prim_name` 是组件在 USD Stage 中的根 prim 名称；`MRS_` 前缀是环境切换器保留的管理命名空间。

可在资产上设置 `randomization.enabled` 和 `x_m`、`y_m`、`z_m`、`yaw_deg` 的 `[最小值, 最大值]`。GUI 勾选回合随机化后，会在数据采集器每次 episode reset 前重新抽样并更新带 `MRS_` 前缀的目标组件。桌面等静态背景不会随 episode 重置。`required_cameras` 会显示为采集提示，但本版不会自动启动或校验相机。当前版本未实现逐回合光照/材质随机化，也不会自动判断任务成功；任务目标作为 LeRobot 的示教文本标签。

`arena_banana_bowl` / `arena_banana_in_bowl` 和 `arena_rubiks_cube_bowl` / `arena_rubiks_cube_in_bowl` 是从 IsaacLab-Arena Robolab 的场景/任务 YAML 映射而来的示范。它们复用上游 maple table、目标物和容器 USD，但为了 OpenFlex 的工作空间手动指定了初始位姿，不会运行 Arena 的 relation placement 求解器；任务成功也仍由操作者判断。其他 Arena YAML 仍需逐项确认资产可达、关系摆位与当前机器人任务含义后，才能标为可导入。

远程模式要求仿真主机能访问同一 HTTPS 资产源；本地相对路径则要求 USD 文件存在于仿真仓库中。
