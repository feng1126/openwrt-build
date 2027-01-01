# MAP R2 / WAPP 编译依赖

HG trial 的 MAP/BS 配置会启用 WAPP。厂商代码的 WAPP ANQP 和参数处理函数直接使用 GAS、WNM 控制结构，因此只打开 `CONFIG_MAP_R2_VER_SUPPORT` 不足以编译这些路径。

包 Makefile 现在配套传入：

```make
CONFIG_MAP_SUPPORT=y
CONFIG_MAP_R2_VER_SUPPORT=y
CONFIG_INTERWORKING=y
CONFIG_WNM_SUPPORT=y
```

- MAP R2 开关生成 `MAP_R2`、`MAP_TS_TRAFFIC_SUPPORT`。
- INTERWORKING 生成 `CONFIG_DOT11U_INTERWORKING` 并链接 `common/gas.o`，提供 `GAS_CTRL`、`GAS_EVENT_DATA` 和 `BSS_STRUCT.GASCtrl`。
- WNM_SUPPORT 生成 `CONFIG_DOT11V_WNM` 并链接 `common/wnm.o`，提供 `WNM_CTRL` 和 `BSS_STRUCT.WNMCtrl`。

修复保留 WAPP 功能，不通过删除函数、伪造结构体或忽略类型错误绕过编译。包 release 升为 3，避免与原 r2 产物混淆。

在准备好工具链、内核与包配置的 OpenWrt 编译目录中，可定向重编：

```sh
make package/custom/mtwifi-an7581/clean
make package/custom/mtwifi-an7581/compile V=s -j4
```

确认编译命令包含上述三个宏，且 `gas.o`、`wnm.o`、`map.o`、`wapp.o` 都参与模块构建。完整固件使用本分支 `bash build.sh` 构建。
