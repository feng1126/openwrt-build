# HG5585 mtwifi 本地增量编译

在 `hg5585f-cu-mtwifi-trial` 分支运行：

```sh
bash build.sh
# 或指定已准备好的 OpenWrt 源码目录和并行数
OPENWRT_DIR=/path/to/openwrt HG_JOBS=8 bash build.sh
```

需要 Linux 编译依赖、Python 3.8+、Git、flock，以及独立的 OpenWrt 源码目录。直接使用现有 checkout，不要求固定提交、不自动 checkout 或拉取 OpenWrt 主源码。移植脚本仍要求 Airoha Linux 6.18 及匹配的补丁上下文；参考构建版本为 `218fac3ebf7d68c9277de724252215edafa3085f`，其他版本是否兼容以实际补丁校验为准。`package/custom/luci-theme-argon` 需提前准备。与原脚本一样，这个源码目录由脚本管理：每次恢复其中受 Git 管理的修改，再生成当前仓库的板级和包补丁。不要在这个目录保留手工源码修改。

## 默认复用与更新

- 保留 `dl/`、`build_dir/`、`staging_dir/`、`tmp/`、`bin/`、`.ccache/`；启用 ccache 和 OpenWrt 自动依赖检查。
- 每次从当前仓库同步自定义包。按内容、文件类型和权限比较，未变文件不重写；已经删除的补丁、旧嵌套目录也会移除。已记录为脚本管理、后续从仓库移除的整个包会在生成 `.config` 前删除；手动准备的 Argon 主题不在删除列表中。
- 记录生成源码的内容指纹。重复生成内容相同的文件会恢复原时间戳，避免重复应用补丁引起无效重编译。
- 包的 Makefile、补丁、源码或安装文件内容有变化，只执行对应包的 `make …/clean`，随后正常构建，确保旧 `.prepared` 等标记不能跳过新补丁。
- Airoha 内核补丁、DTS、平台文件或内核配置变化时执行 `make target/linux/clean`。会重建内核及相关模块，保留工具链和 ccache。
- 第一次从旧脚本迁移且已有编译目录时，保守清理内核和自定义包一次，后续使用内容指纹判断。首次迁移不会和日后的无改动增量构建一样快。
- 准备状态仅在必要清理全部成功后保存；编译途中失败时保留已经生成的对象文件，重跑可继续。锁阻止两个脚本同时操作同一源码目录。

这里的“最新补丁”指**当前仓库检出的文件**，包括未提交的本地补丁修改；脚本不自动 `git pull`。需要远端最新版本时先更新构建仓库，再运行。

## Feeds 与全量清理

默认首次获取 feeds，后续复用；修改 `feeds.conf.default` 也会触发更新。升级上游 feeds 时：

```sh
HG_UPDATE_FEEDS=1 bash build.sh
```

已有完整 feeds 并且明确不更新时可用 `HG_UPDATE_FEEDS=0`。更新后仍检查变更内容并重建受影响的包；脚本管理的 LuCI/ZeroTier/SmartDNS 修改会重新应用。

需要完全重新生成工具链和固件时：

```sh
HG_CLEAN=1 bash build.sh
```

这会删除 `build_dir/`、`staging_dir/`、`tmp/`、`bin/`，仍保留下载缓存和 ccache。不要只删 `.hg-build-cache/` 来追求更快编译，删除它会触发一次保守迁移检查。

产物在 `openwrt/bin/targets/airoha/an7581/`。日志在 `openwrt/logs/`，其中 `incremental-clean.log` 记录定向清理；`.hg-build-cache/clean-targets` 记录本次清理目标，`prepared.json` 保存源码内容指纹。

## 验证

```sh
bash -n build.sh
python3 tests/test-hg-build-cache.py
```

回归检查覆盖相同源码重用、旧时间戳的新补丁、删除补丁、生成补丁重建、内核/用户态配置区分、feed 包映射、清理失败重试、嵌套目录与链接类型变化。该检查不代替完整固件编译。
