# 杀戮尖塔2 实时胜率助手 (Slay the Spire 2 Zero-Mod Win-Rate Overlay)

专为 **《杀戮尖塔2》（Slay the Spire 2 v0.114.0）** 打造的**免 Mod** 实时游戏内悬浮窗决策助手。采用纯 Python 标准库 + 自包含 ClrMD 内存直读模块（`bin/Sts2MemReader.exe`），支持单人与多人联机（自动识别本地玩家与实时地图），无需安装任何游戏 Mod、不修改游戏文件。

## 核心特性

- **零 Mod 内存直读 (`sts_assistant/mem_reader`)**：通过只读方式实时读取《杀戮尖塔2》(.NET 9) 进程内存状态，自动识别战斗、选牌、附魔/升级/变化/删牌、药水替换、路线规划、篝火、商店与事件界面。
- **全量 v0.114.0 数据与 22 种附魔策略**：内置 700 张 v0.114.0 卡牌强度评级、全部 22 种附魔评分规则（含符文金字塔与沉稳冲突、特斯卡塔拉余烬避开基础打击等）。
- **战斗出牌束搜索 (`sts_assistant/engine/combat.py`)**：
  - 精确到敌方个体意图、多段攻击、力量/虚弱/易伤、人工制品、缓冲、无实体、荆棘、镀层、奥利哈刚、死灵奥斯提/灾厄、摄政王星辉/锻造。
  - 支持安全毒杀判定、回合末自伤手牌识别、双截棍/钢笔尖计数与药水止损/斩杀结合评估。
- **全场景决策引擎**：抓牌构筑规划、动态规划路线图、篝火回血/敲牌比较、商店折扣遗物（会员卡/快递员）优先与添水/灵质拦截、先古/普通事件解析。
- **杀戮尖塔 2 简洁深青暗金悬浮窗 (`sts_assistant/ui/overlay.py`)**：自动吸附游戏窗口右上角，`F8` 切换鼠标穿透，`F9` 折叠/展开。

## 快速启动（Windows）

### 方式一：下载免 Python 绿色版（推荐）

1. 前往 [Releases 页面](https://github.com/yzkkkk/sts2-winrate-assistant/releases/latest) 下载最新的 `STS2WinRateAssistant-*-win64.zip` 压缩包并解压到任意目录（内置运行环境，**无需安装 Python**）。
2. 启动《杀戮尖塔2》。
3. 双击解压目录中的 **`STS2WinRateAssistant.exe`** 即可启动悬浮窗。

### 方式二：从源码启动

1. 确保已安装 Python 3.10+（无需额外 `pip install` 任何第三方依赖）。
2. 启动《杀戮尖塔2》，然后双击根目录的 **`启动助手.bat`**，或执行：

```powershell
python run_assistant.py
```

## 运行单元测试

```powershell
python -m unittest discover -s tests -v
```
