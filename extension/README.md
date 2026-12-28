# 嘉立创 EDA 专业版 `.eext` 扩展面板（M4 已完成可导入包）

本目录包含面向 **嘉立创 EDA 专业版（EasyEDA Pro）** 的完整扩展源码、交互式省钱面板与零依赖 `.eext` 打包脚本，支持客户端 **在线（`ONLINE`）/ 半离线（`HALF_OFFLINE`）/ 纯离线（`OFFLINE`）** 全模式运行。

## 打包构建 `.eext`（无需 Node.js，纯 Python 3.11+）
```bash
python3 extension/build_eext.py
```
构建产物：`extension/build/dist/jlc-smt-cost-saver_v0.2.0.eext`

## 在嘉立创 EDA 专业版中本地导入体验
1. 打开嘉立创 EDA 专业版，点击顶部菜单 **高级 → 扩展管理器**（V2 版为 **设置 → 扩展 → 扩展管理器**）。
2. 点击 **导入**，选择 `extension/build/dist/jlc-smt-cost-saver_v0.2.0.eext`。
3. 切到 **已安装** 列表开启本扩展（如需在线查实时库存，请同时勾选 **允许外部交互**）。
4. 打开任意原理图或 PCB，点击顶部菜单 **SMT 省钱助手 → 一键体检与省钱面板...** 即可开始扫描、勾选与一键写回！

> 提示：你也可以直接用浏览器打开 `extension/iframe/panel.html`，点击「加载演示板数据」即时预览完整交互面板。
