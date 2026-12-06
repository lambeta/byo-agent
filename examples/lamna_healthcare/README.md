# Lamna Healthcare 本体示例（本地 SQLite + `byo-ontology/1`）

这是 Microsoft Fabric IQ 官方实验 **Lamna Healthcare** 本体建模案例的本地可运行版本：同一套医院实体与关系，落到仓库自带的 SQLite 本体存储（`byo-ontology/1`）里，并自带确定性造数、导入器和 6 条图查询。

- 参考来源：<https://raw.githubusercontent.com/MicrosoftLearning/mslearn-fabric/main/Allfiles/Labs/27-28/setup-ontology.ipynb>
- 本地写入 API：`byo/ontology/store.py`（`OntologyStore`）
- 本地查询 API：`byo/ontology/query.py`（只读 Cypher 子集）
- 导出格式：`byo-ontology/1` JSON

## 这个示例能证明什么

1. 用仓库自己的存储 API 建 6 个对象类型、5 个关系类型；
2. 离线生成并写入 **649 个对象、647 条关系**；
3. 用仓库自己的 Cypher 编译器/执行器跑通 6 条查询（含 3 跳患者定位、异常生命体征、ICU 名单、可用设备、科室床位）；
4. 构建出的 JSON 可重复（固定随机种子、固定 `exported_at`），重新构建逐字节一致；其中 `exported_at` 是 `2025-11-03T00:00:00Z` 这个为可重复性写死的哨兵值，不是真实导出时间（仓库自己的导出器会写当前时间）。

## Fabric 概念 → 本地模型

### 实体类型（lakehouse 表 → 对象类型）

| Fabric 实体 / 表 | 本地对象类型 | 键 | 主要属性 |
| --- | --- | --- | --- |
| `Hospitals` | `Hospitals` | `HospitalId`（number） | 名称、城市、州、床位数、是否教学医院 |
| `Departments` | `Departments` | `DepartmentId`（number） | 名称、楼层、所属医院 |
| `Rooms` | `Rooms` | `RoomId`（number） | 房间号、类型、床位数、所属科室 |
| `Patients` | `Patients` | `PatientId`（number） | 姓名、出生日期、入院日期、性别、主诊断、当前病房 |
| `VitalSignEquipment` | `VitalSignEquipment` | `EquipmentId`（string） | 设备类型、开始监护日期、绑定的患者、状态 |
| 事件表 `VitalSignsReadings` | `VitalSignReadings` | `ReadingId`（number） | 记录时间（ISO-8601 UTC 字符串）、心率、血氧、呼吸频率、体温、设备号 |

### 关系类型（relationship types）

| Fabric 关系 | 本地 `link_type` | 方向（source → target） | 基数 |
| --- | --- | --- | --- |
| 科室属于医院 | `inHospital` | `Departments` → `Hospitals` | `many_to_one` |
| 病房属于科室 | `inDepartment` | `Rooms` → `Departments` | `many_to_one` |
| 患者入住病房 | `admittedTo` | `Patients` → `Rooms` | `many_to_one` |
| 监护设备分配给患者 | `assignedToPatient` | `VitalSignEquipment` → `Patients` | `many_to_one` |
| 读数由设备记录 | `recordedBy` | `VitalSignReadings` → `VitalSignEquipment` | `many_to_one` |

### 关于基数（cardinality）

本地 store 与 Fabric / openKMS 的基数方向一致：基数按 source → target 读，`many_to_one` 表示「一个来源只有一个目标、一个目标可以有多个来源」，所以多个科室可以挂到同一家医院下，647 条关系照常写入。命名上只有连接符不同：openKMS 的 JSON 用连字符（`many-to-one`），byo 用下划线（`many_to_one`）；本示例的 `model.py`、`ontology.json` 和写进 store 的值都用后者。

## 数据量

| 对象类型 | 数量 |
| --- | ---: |
| `Hospitals` | 2 |
| `Departments` | 5 |
| `Rooms` | 18 |
| `Patients` | 24 |
| `VitalSignEquipment` | 24 |
| `VitalSignReadings` | 576 |
| **对象合计** | **649** |

| 关系类型 | 数量 |
| --- | ---: |
| `inHospital` | 5 |
| `inDepartment` | 18 |
| `admittedTo` | 24 |
| `assignedToPatient` | 24 |
| `recordedBy` | 576 |
| **关系合计** | **647** |

数据细节：2 家医院（Seattle 主院区 + Bellevue 北院区）、5 个科室（ICU、急诊、外科、心内科、肿瘤科）、18 间病房、24 位患者（保留实验里的 Kerry Allen、Casey Morgan、Elijah Thompson、Priya Desai、Maya Robinson）、24 台监护设备；每台设备从 `2025-11-03T08:00:00Z` 起每 5 分钟一条读数，共 24 条（到 `09:55:00Z`），合计 576 条。患者 1、2、3、5 在窗口内恶化（心动过速 / 低氧 / 发热），保证异常生命体征查询有结果。所有值由 `random.Random(20251103)` 固定生成；生成器把心率、血氧、呼吸、体温分别限制在 55–105、88–100、10–24、36.0–39.5 的取值包络内，而 `ontology.json` 里实际出现的最小–最大范围是心率 62–105、血氧 88–99、呼吸 12–23、体温 36.3–39.1。

## 运行（一条命令看完整效果）

```bash
cd /Users/qian.yan/Projects/Private/byo-agent
.venv/bin/python -m examples.lamna_healthcare.run
```

`run.py` 会在临时目录里建 home、调用 `load.py` 导入、依次执行 Q1–Q6 并打印表格，最后输出：

```text
OK lamna healthcare ontology: 649 objects, 647 links, 6 queries
```

任何对象/关系数量不等于 649/647，或 Q3 查不到异常读数，都会打印 `FAIL` 并以 1 退出。

## 分步命令

```bash
# 1) 构建可提交的 byo-ontology/1 JSON（默认写 examples/lamna_healthcare/ontology.json）
.venv/bin/python -m examples.lamna_healthcare.build

# 2) 构建到别处，验证可重复（应无输出差异）
.venv/bin/python -m examples.lamna_healthcare.build --output /tmp/lamna_build.json
cmp /tmp/lamna_build.json examples/lamna_healthcare/ontology.json && echo BUILD-DETERMINISTIC

# 3) 导入本地 home（--reset 会先删掉这 6 个类型再全量重建）
rm -rf /tmp/lamna_home
.venv/bin/python -m examples.lamna_healthcare.load --home /tmp/lamna_home --reset

# 4) 用仓库 CLI 导出，核对计数
.venv/bin/python -m byo ontology --home /tmp/lamna_home export --output /tmp/lamna_export.json

# 5) 不带 --reset 再导入一次：应拒绝并退出 2
.venv/bin/python -m examples.lamna_healthcare.load --home /tmp/lamna_home
```

注意：本仓库的 `--home` 是 `byo ontology` 这一层参数，必须写在 `export` 之前（`byo ontology --home PATH export --output PATH`），写成 `byo ontology export --home ...` 会被 argparse 拒绝。

## 六条查询

| 编号 | 内容 | 说明 |
| --- | --- | --- |
| Q1 | 患者 3 跳定位 | `Patients → Rooms → Departments → Hospitals` |
| Q2 | 房间/患者总数 | 两个独立的 `COUNT(*)` 查询，合并成一张表打印 |
| Q3 | 异常生命体征 | `HeartRate > 100`，按时间倒序取 20 条 |
| Q4 | ICU 名单 | 按科室名过滤、按房间排序 |
| Q5 | 可用设备 | `Status = 'Available'` |
| Q6 | 科室床位 | 房间 → 科室，列出每间病房床位数 |

查询只使用 `compile_query` 支持的语法：单个 `MATCH`（≤4 节点 / ≤3 关系）、`WHERE` 的 `=`/`>` 等比较、`RETURN ... AS ...`、`ORDER BY`、`LIMIT`；没有 `GROUP BY`，聚合只有整表 `COUNT(*)`，所以 Q2 用两条查询而不是分组统计。

## 刻意不建模的部分

- **没有时间序列绑定。** Fabric 的 eventhouse 把 `VitalSignsReadings` 当流式时序表，能做窗口聚合、物化视图、实时仪表盘；本地 store 只有对象和关系，所以读数被建成普通对象 `VitalSignReadings`，靠 `recordedBy` 关系挂到设备。时间范围查询只能在属性上比较。
- **`RecordedAt` 是字符串。** 本地 `value_type` 只有 `string | number | boolean | date`，`date` 只接受 `YYYY-MM-DD`，没有 datetime 类型；因此 `RecordedAt` 存 ISO-8601 UTC 字符串（如 `2025-11-03T08:05:00Z`），这样既保留分钟精度，也能用 `ORDER BY` 排序。
- **不调用任何 Fabric API。** 不连 OneLake / Eventhouse / Power BI / Activator，不下载实验数据；数据完全离线生成。
- **没有复合键、关系属性、继承、多值属性。** 每个类型只有一个不可变键；所有关系无属性。
- **没有真实患者数据。** 姓名和诊断是演示数据，不指向任何真实个人。
