# CamRecovery15 重构建议（高层）

> 范围：本仓库的 CamRecovery15（CR15）后端与两端前端。
> 目标：让**机型能力、存储路线、任务流程、平台适配**各有清楚边界，同时保持现有的备份/恢复安全性和可恢复性。

## 现状

CR15 由三部分组成：

- macOS：`native/CameraRecoveryApp.swift`（SwiftUI）
- Windows：`windows/app/`（Electron），`windows/worker_entry.py` 负责平台入口
- 共用后端：`recovery_tool/`（Python）

后端入口是 `task_worker.py` 的 JSONL 请求循环；`task_backend.py` 的 `Backend` 把连接、备份、恢复、SD 引导恢复等工作串起来。任务状态主要写在磁盘上的 `task.json`、manifest、journal 和 receipt 中，而不是依赖内存状态。

现有设计里值得保留的部分：

- **磁盘状态优先**：任务中断后可以按 receipt/journal 续传或重新判断。
- **写事务与回读**：`write_transaction.py` 对 fragment 的写入、读回、重试和中断恢复有明确状态。
- **共享后端**：macOS 和 Windows 不会各自实现一套危险操作逻辑。
- **离线测试较扎实**：约 51 个 Python 测试文件、526 个测试方法（另有 Windows/JS 检查）。

## 主要摩擦

1. **`task_backend.py` 职责过宽**
   截至 v0.5.3，该文件约 2,750 行，`Backend` 有 36 个方法，其中 `restore_run` 约 330 行。它同时承担机型选择、能力校验、流程编排、部分协议判断和结果语义，是典型的上帝对象。

2. **机型分支分散**
   文件里有大量 `camera_model` 判断。新增机型或改变支持状态时，容易漏掉某个 preflight 或分支。

3. **机型清单存在多份副本**
   机型 id、显示名、平台、实验/已验证状态目前在 Python、Swift、Electron 各自维护。`sd_models.py` 虽然是后端权威，但前端仍需要硬编码兼容列表。

4. **Windows 专属行为通过子类覆盖整个生命周期**
   `WindowsRestoreBackend` 覆盖 `prepare` / `restore_run`。一个平台细节可能绕过或改变另一条存储路线应有的 preflight；之前 M3 raw snapshot 被旧 `verified.json` preflight 误拒，就是这种耦合的例子。

5. **Action 协议依赖约定**
   `task_worker.py` 使用长串 `if action == ...`，结果和错误补偿也集中在一个 `handle()` 中。前后端对 action、状态值和结果字段的理解缺少单一、可验证的 schema。

6. **模块平铺、少量循环依赖、文档版本滞后**
   `recovery_tool/` 的文件全部平铺在根级；stock/SD 模块之间存在小 import cycle。`docs/development.md` 的版本说明也落后于 README。

## 建议的方向

### 1. 让机型能力成为一份数据

把机型 id、显示名、family（CXD90045 / CXD90057）、具体机种、transport、storage route、已验证/试验状态、卡槽、是否需要 boot0 等收进一份 machine-readable 的 `ModelProfile` / `models.json`。

- Python 后端是权威来源。
- Swift 和 Electron 从后端拉取并渲染，最多保留一个很少更新的启动 fallback。
- 增加一个跨端一致性测试，防止三份列表漂移。

### 2. 把 storage route 变成显式对象

由 profile 选择一条 `StorageRoute`，例如普通快照路线（`snapshot.py`）或 CXD90045 raw 存储路线（`m3_storage.py`）。路线对象统一提供：

- 输入验证 / preflight
- 读取计划
- 备份或恢复执行

**不要强行合并两套算法**。`m3_storage` 和 `snapshot` 的协议差异是真实的；应该统一的是上层选择、验证和编排方式。

### 3. 按 use case 拆分 `Backend`

把连接、备份、恢复、SD 引导恢复等拆成独立 use-case 模块；`Backend` 最后只做依赖组装和薄 facade。优先移动 `restore_run`、`prepare`、`apply` 里的大段流程，先原样搬迁、不改变行为。

### 4. 收紧 action 协议

用 action 注册表替代长 if/elif；逐步给请求和结果加上 dataclass / TypedDict（或 JSON Schema）。统一状态值和错误 envelope，让 `task_worker` 只做传输，不再承担业务分支。

### 5. 把平台差异缩成 hook

Windows/macOS 平台层只提供真正与 OS 有关的能力：磁盘空间检查、I/O 诊断、设备枚举或提权辅助。不要在平台子类里重新决定存储路线或跳过路线自身的校验。

### 6. 最后再整理模块和文档

- 按领域分成 `models/`、`routes/`、`usecases/`、`worker/`、`platform/` 等目录。
- 先打破 stock/SD 的循环依赖，把共享常量下沉到 leaf module。
- 文档版本号只留一处；根目录的历史 plan 文件归档到 docs/history。

## 推荐顺序

1. **0 风险准备**：固化现有 golden tests 和关键 receipt 快照。
2. **单一机型清单**：先解决“三端名单不一致”和机型能力分散。
3. **Action 注册表 + 类型化结果**：不改业务逻辑，只收紧边界。
4. **按 use case 拆 `task_backend.py`**。
5. **引入 `StorageRoute` 接口和 `ModelProfile` 路线选择**。
6. **缩小 Windows hook**；清理 import cycle / 文档。

每一步都保持现有测试通过，且不改变现有任务 receipt 语义。遇到需要改变行为的地方，单独做一次变更和硬件验证。

## 不做什么

- 不为“优雅”强行合并差异很大的存储实现。
- 不一次性大改目录或重写结果格式。
- 不在没有离线回归和真机验证的情况下改动写入/恢复状态机。

## 成功标准

- 新增一个机型或改变验证状态，只需要改一处能力清单。
- 前端不再各自维护一份完整支持列表。
- 增加一个 platform 适配，不再覆盖另一条路线的主流程。
- `task_backend.py` 明显变小，具体路线和 use case 可以独立测试。
- 旧任务、journal、receipt 仍可读，现有恢复安全性不降低。
