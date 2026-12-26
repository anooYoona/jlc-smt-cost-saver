# 标准化测试案例集（Regression Cases）

本目录用于存放**独立可复现、版权清晰且经实板/官网校验过的工程案例**（计划在完成官网计价实测校准后纳入 ≥ 3 个完整 `.eprj3` 工程与 1 组异常防烧板合成对抗集）。

> 当前阶段所有离线回归与红线测试均位于 `tests/` 中，不依赖任何仓库外部路径；对任意本地工程可直接通过 `jlc-smt-saver optimize --project <xxx.eprj2|xxx.eprj3>` 与 `export-order` 进行独立验证与官网对账。
