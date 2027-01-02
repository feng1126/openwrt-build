# HG5585F MT7916：Airoha NPU 移植调查与验收条件

状态：**RX/TX 主机传输层与厂商 RX 入口原型已实现，完整硬件卸载尚未接通**。
普通固件默认关闭实验传输模块；本次没有改变实机 DMA、内存预留或固件选择。

r11 更新：已增加独立 TX 描述符队列、提交所有权与完成/停止回收，见
[NPU-TX-TRANSPORT.md](NPU-TX-TRANSPORT.md)。它与 RX 一起编入原实验模块，
另已补齐 IRQ/NAPI 调度，接入顺序和实机 provider 核对见
[NPU-BACKEND.md](NPU-BACKEND.md)。默认仍关闭；厂商 TXWI/token、硬件握手、
调度层的驱动挂接、停止协议与 PPE 尚未接通，
不能据此开启完整卸载。下文 r7/r9/r10 的实机记录是此前各次调查的状态。

最新 mt76 的 provider 引用、token 分区和实际停止序列，以及通用固件/旧
MT7916 固件的差异见 [MT76-NPU-COMPARISON.md](MT76-NPU-COMPARISON.md)。已新增
provider-aware attach，但尚无厂商驱动调用者。旧固件的 SET24 也未实现 mt76
的停止语义，GET0 固定返回 0 不能作为静止证明。

2027-01-02 诊断更新：已将本目录 `files/` 中的被动采集脚本安装到
`10.10.10.25` 的持久化 overlay。按用户要求关闭调试日志，已取消开机摘要，
采集工具只在手动调用时输出。安装前后 network、
wireless、dhcp、firewall 四个配置文件 SHA256 校验一致。诊断期间为当前工作机
临时放行了 SSH，操作结束后删除该临时规则。没有替换正在运行的 r7 驱动，
没有刷入完整新固件；017～020 的内核修改需通过正式 OpenWrt 构建后安装。
旧 r7 没有这些 sysfs 日志开关，不能即时单独关闭它的 HG_BW；不通过全局
抑制内核信息来伪装该日志已关闭。

## 本次已实现的代码

- `experimental/airoha-rx/hg_npu_rx.c`：24 字节 host descriptor 的 coherent DMA
  缓冲区管理、32 位地址范围检查、RX 描述符所有权、受预算限制的接收轮询、
  连续分片重组、未完成帧保留、异常/OOM 丢弃回收、统计与启停内存保护。
- `experimental/airoha-rx/hg_npu_tx.c`：r11 的 208 字节 TX 主机队列、
  提交成功才接管 skb、元数据/载荷边界、完成索引范围与预算、停止后回收。
  尚未连接厂商 TXWI/token 与实际硬件，详见上述 TX 文档。
- `experimental/airoha-rx/hg_npu_backend.c`：按频段的共享 IRQ、NAPI 预算及
  rearm、独立 TX 完成工作和分阶段暂停/回收。没有 driver 调用者和固件初始化，
  不自动申请 IRQ、发布 DMA ring 或接管 WFDMA。
- `016-mtwifi-airoha-npu-rx-bridge.patch`：导出 `hg_mtwifi_npu_receive()`，
  校验 RMAC 长度/可变组/硬件频段，仅把普通 RX 数据交回厂商解析器。
  按实际 HIF 频段选择接收资源，不根据 5G-first 接口数组顺序推断。
  仅对后端明确标记为 NPU 已重排的包跳过第二次软件 BA 重排。
- `CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT`：默认 `n`，可选择编译实验
  `hg_mtwifi_npu_rx.ko`；r11 同时包含 TX 库。模块不自动加载，也不会自行配置 NPU/WFDMA。
- 只读前置检查与实际 C 代码的 ASan/UBSan 回归测试。
- `017-mtwifi-npu-runtime-diagnostics.patch`：只读诊断 ABI、模块级桥接
  提交/丢弃计数、按需输出缓存的 RX/TX ring 布局与索引，逐包丢弃日志默认关闭。
- `018-mtwifi-gate-periodic-he-advertisement-logs.patch`：频繁构造 AP HE
  能力时的日志默认关闭，避免覆盖有用的定位信息。
- `019-mtwifi-ordinary-rx-drop-diagnostics.patch`：在普通接收路径增加
  按需、限速的 `HG_RX` 日志，区分 802.3/802.11 接收许可失败、handler 拒绝、
  硬件安全错误标志和 RX 描述符检查失败，不改变接收决策或错误计数。
- `020-mtwifi-disable-bandwidth-and-mlme-debug-by-default.patch`：关联阶段
  `HG_BW` 和跨频段 `HG_MLME` 也默认关闭，通过独立模块参数手动开启。
- 固件离线兼容性检查、被动采样命令，随正常驱动软件包安装；无自动日志任务。

公开 SDK 源码已经找到并按提交和 SHA256 固定，见
`experimental/airoha-rx/references.json`。无需因为此前缺少这部分参考源码
而停留在参数猜测。实验实现不复制 SDK 的 skb 指针、硬编码 MMIO 回调或全局
重组变量，接收的 skb 使用标准内核分配/释放路径。

**当前缺少的集成代码**仍包括固件/队列握手、IRQ/NAPI 调度层的驱动挂接、WFDMA
数据队列切换、已经证实的停止/复位协议，以及 TX token/WCID/PPE 流表数据面。
因此这批代码还不能开启实际硬件加速，不能据此刷机后宣称已经生效。

### 原型 API 与边界

1. 后端从正确的 NPU DMA device 调用 `hg_npu_rx_alloc()`；此时只分配内存。
2. 使用 `hg_npu_rx_get_layout()` 得到队列布局。发布给硬件前必须调用
   `hg_npu_rx_mark_live()`，使模块与缓冲区保持存活。发布失败也必须先
   证实 DMA 已停止，再标记 quiesced；握手超时不能直接释放缓冲区。
3. IRQ/NAPI 的唯一消费者调用 `hg_npu_rx_poll()`；`consumed` 回调负责
   正确更新该固件的消费索引，`receive` 获得复制后的 skb 所有权。
4. 停止生产者 DMA，关闭并同步 IRQ/NAPI/poll，随后调用
   `hg_npu_rx_mark_quiesced()` 和 `hg_npu_rx_free()`。活跃队列拒绝释放。

生命周期操作由后端串行化；后端还需确保回调、adapter 和 context 生命周期。
此 API 没有用“软件标志已清除”代替硬件停止确认。

本版接收解码遵循旧 MT7916 协议：`LEN` 是整包长度，普通包不要求 `LAST`；
分片包校验序号、分片数、整包长度和最后一片标志。只支持连续分片，遇到
交织/不匹配分片保守丢弃并重新同步；这项限制必须在实机压力测试中处理。
复制接收以便先验证所有权，不是已完成 page-pool/零拷贝性能优化。

## 已核对的实机状态

2027-01-02，HG5585F CU、Linux 6.18.71、`mt_wifi`：

```text
firmware_selection=driver_default
selected_firmware=airoha/en7581_npu_rv32.bin,airoha/en7581_npu_data.bin
memory_regions=binary
npu_driver_bound=yes
wifi_driver=mt_wifi
mt7916_firmware_installed=yes
wlan_npu_irq_handlers=0
result=not_verified
```

设备树没有 `firmware-name`，按对应驱动默认值选择通用固件。
`en7581_MT7916_npu_*.bin` 文件存在，不能证明其已被载入。
只有 `binary` 预留区；没有新版 mt76 WLAN 数据路径使用的其他预留区。
通用 NPU mailbox/watchdog IRQ 已注册，不等于 WLAN 接收 IRQ 已注册。
WLAN IRQ 检查只识别已知 handler 名称，不能排除其他未识别的实现。

以上均不排除有线 PPE 正常工作，也不构成无线卸载已经开启的证据。

## 两套参考实现必须区分

1. 当前 [mt76 NPU 通用层](https://github.com/openwrt/mt76/blob/master/npu.c)
   及 [MT7996/MT7992 适配](https://github.com/openwrt/mt76/blob/master/mt7996/npu.c)：
   使用 Airoha 内核 API、NAPI、page pool、NPU RX/TX 队列、token 回收和
   Netfilter flowtable。MT7996 的 RRO/MSDU 队列不能当作 MT7916 队列使用。
2. [旧 MT7916 mt76 SDK 补丁](https://dev.iopsys.eu/feed/openwrt-core/-/blob/helen_r15/package/kernel/mt76/patches/airoha/5003-mt76_support_woe_npu.patch)
   及 [DBDC onboarding 修复](https://dev.iopsys.eu/feed/openwrt-core/-/blob/helen_r15/package/kernel/mt76/patches/airoha/5004-fix_mt7916d_onboarding_npu_can_not_work_issue_v1.patch)：
   依赖 `modules/npu/wifi_mail.h`、`WIFI_MAIL_API_*` 和
   `fromHostadptPktHandle_hook`。后者的实现并不在这个 mt76 补丁内。
   SDK 中的 skb 回收、buffer ID、mailbox 参数和 WOE/以太网依赖需要移植，
   不能用几个宏替代。旧代码的返回值约定与上游 API 也不同。

当前 7.6.7.3 厂商驱动提供的是 MT798x WARP/WHNAT 插件，未实现 Airoha 接口。
不能通过设置 `WHNAT=1` 或加载 `mtk_warp` 补足缺少的数据面。

软件包 r9 显式向厂商 Kbuild 传入 `CONFIG_WLAN_HOOK=n`、
`CONFIG_WHNAT_SUPPORT=n`、`CONFIG_FAST_NAT_SUPPORT=n`，防止继承的构建设置
误启 MT798x 专属路径。否则 `RtmpOsPktNatMagicTagInvalid()` 会引用当前内核
没有提供的 `FOE_TAG_PROTECT`，出现赋值左值错误。没有添加假的 FOE 宏，也没有
覆盖 skb 私有区来绕过错误；此限制不修改以太网 PPE 或防火墙 NAT 配置。
独立的 `CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT` 实验选项继续默认关闭。

## 可复用的内核机制与需要实现的适配

| 环节 | 参考接口 | 当前需要补齐的内容 |
|---|---|---|
| 生命周期 | `airoha_npu_get/put`、`airoha_ppe_get_dev/put_dev` | probe 依赖、失败回退、remove/复位时有序撤销 |
| 固件协议 | `airoha_npu_wlan_send_msg/get_msg` | MT7916 型号、主/辅 PCIe HIF、ring 参数与实际固件版本匹配 |
| RX 所有权 | mt76 `npu.c`、旧 SDK host adapter | NPU/主机 buffer 的来源、长度、DMA 同步、归还和异常回收 |
| WLAN IRQ/NAPI | `airoha_npu_wlan_*irq*` | 接收预算、补充缓冲区、屏蔽/重开、reset 同步 |
| RX slow path | 厂商 `hif_pci.c`、`ap_data.c` | NPU 异常/管理帧重新接入厂商 RX 解析，不丢失 WCID/频段 |
| TX/token | mt76 NPU TX 队列 | 厂商 TXWI、token 分配/完成回收、防双重释放与耗尽 |
| 站点/路径 | `ndo_fill_forward_path`、`DEV_PATH_MTK_WDMA` | 硬件频段、BSS、WCID、授权状态、离线后立即失效 |
| Flowtable | `ndo_setup_tc`、PPE `setup_tc_block_cb` | 注册/解绑、IPv4/IPv6/VLAN/PPPoE，保持软件路径可用 |
| RX 流学习 | `airoha_ppe_dev_check_skb` | 仅使用有效 NPU reason/hash，不为普通 skb 伪造 FOE 索引 |

不要先发布 `DEV_PATH_MTK_WDMA` 或 `NETIF_F_HW_TC` 再补数据面：PPE 可能
把已经绑定的流直接送到尚未初始化的无线出口。只有队列、固件和站点路径
全部就绪后才能发布卸载能力，停用时先撤销流，再停 DMA/IRQ，最后释放内存。

## 下一阶段的具体输入

### 当前固件的停止协议阻塞

已直接核对仓库中的 MT7916 固件及三个本地修补版本，而非仅根据 SDK
命令名称推断功能。`scripts/check-mt7916-npu-firmware.py` 先验证代码与数据
映像的完整 SHA256，再验证数据映像的命令分发表及对应指令字节：

| SET_WAIT 命令 | 代码映像内偏移 | 核对结果 |
|---|---|---|
| 2：NPU_INIT_DONE | `0x9fa0` | 直接返回成功，不检查 payload；传入 0 不能作为停止确认 |
| 13：PCIE_STATE | `0xa31a`，调用 `0x9446` | 忽略 payload，将所选接口标志置 1；未实现经此参数停机 |
| 27：INODE_STOP_ACTION | `0xa124`，调用 `0x971e` | 打印 `not support on 791X` 后返回成功 |
| 24：INODE_TXRX_REG_ADDR | `0xa088`，调用 `0x976c` | 未实现 mt76 selector 4/6 的停止流程 |

补查 GET0：handler `0xa396` 调用 `0x93b4`，打印后固定返回 0。因此不能把
mt76 的 SET24 + GET0(selector=3) 成功返回，当作旧 MT7916 已完成停止。

这些是固件文件偏移，不是主机 MMIO 地址。第 27 项针对 inode 命令，不能
据此断言所有硬件停机方法都不存在；结论仅为上述成功应答不能证明 WLAN
DMA 已停止。强制转 CPU 也不等于停止向主机 RX 缓冲区 DMA。

在找到与此固件匹配、可验证的停机/复位流程前，不实现依赖虚假停止确认的
队列接管、失败释放或模块卸载，也不发布 PPE 无线出口能力。需要补齐的是
硬件协议依据，而非再增加一个软件 enabled 标志。不得通过重启共享 NPU
来试探停机效果，否则可能同时影响当前有线转发。

检查器对已知固件输出 `blocked_unverified_quiescence`，对其他映像输出
`unverified_firmware`；均返回退出码 2，不会将未知版本当作兼容版本。
它是离线诊断工具，目前没有接入启动路径，不能单靠该工具阻止外部代码
启用 NPU。完整移植仍未完成；提交的范围是实验原型和诊断能力。

已获得公开 MT7916 v7.6.2.3 的 `hif_pci.c`/`cmm_data.c`，以及另一份 SDK
中的 `hostadpt.c`、`wifi_mail_type.h`、`npu_host_adpt.h`。两份 SDK 不是当前
固件对应关系的实机证明，后续仍需核对实际固件的 mailbox 命令、RX 索引、
DBDC/HIF 布局、停止确认与有线 PPE 兼容性，然后才实现和启用队列接管。

还需核对 MT7916 NPU 固件是否支持现有 Linux Airoha PPE 的表项布局及通用
有线转发路径；不能只改 `firmware-name` 后就沿用全部有线控制协议。
此确认完成前，保留现有可工作的通用 NPU 固件。

## 检查方法

### 能否通过路由器参数直接开启

当前 r9/r10 代码不能。现有选项的实际作用如下：

| 名称 | 类型 | 实际作用 |
|---|---|---|
| `hg_npu_debug` | 模块运行参数 | 限速打印接收桥的丢弃原因，默认关闭 |
| `hg_npu_diag_abi` | 只读模块参数 | 标识本版诊断接口，不能启动硬件 |
| `CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT` | 构建选项 | 编译独立 RX/TX 内存/描述符库，不注册硬件后端，不自动加载 |
| DAT `WHNAT` | 旧厂商配置 | 对应 MT798x 插件；本 AN7581 构建关闭其旧接口，不能作为 Airoha 启动开关 |

代码检查：016 只导出 `hg_mtwifi_npu_receive()`；实验模块只导出分配、轮询及
生命周期函数；r11 另有显式 arm/run/pause 的 IRQ/NAPI 调度 API，但仍缺
连接 adapter 的调用者和硬件 probe/初始化。当前
补丁链没有调用 Airoha WLAN mailbox/预留区初始化，也没有挂接 PPE 的
`ndo_fill_forward_path`/`ndo_setup_tc`。因此加载库或修改日志参数不会使 NPU
接管无线队列。应先实现并验证后端 start/stop、IRQ/NAPI、TX 回收及 PPE，
才能提供有实际作用的运行时 enable 参数。

已知固件的成功应答也不能单独充当停止确认，见上面的固件协议阻塞说明。
本次未添加虚假的启动开关，也未在实机切换共享 NPU 固件或 DMA 队列。

最新 r10 的 MAC/FORTIFY 兼容及帧长度修复见 [RUNTIME-COMPAT.md](RUNTIME-COMPAT.md)，
这些修复不会改变 NPU 后端尚未接通的状态。

普通固件安装后，或使用同样文件覆盖安装诊断脚本后，可运行：

```sh
hg-wifi-offload-diag status
hg-wifi-offload-diag --samples 10 2
logread | grep HG_NPU
```

采样数量及间隔均限制为 1～60，输出两频段接口计数、NET_RX/NET_TX softirq
和相关 IRQ。固件哈希明确标记为 `installed_firmware_sha256`，不能视为正在
执行的固件哈希。计数的增量反映采样期间的现有流量，不能当作 iperf 吞吐测量。
旧驱动缺少诊断 ABI 时输出 `unknown`，不执行未实现的私有 show 命令。

包含 017～020 的新驱动安装并加载后，可按需采集：

```sh
hg-wifi-offload-diag --driver
# 等价的缓存状态查询；结果进入内核日志，不写寄存器或清零计数：
iwpriv ra0 show hg_npu
echo 1 > /sys/module/mt_wifi/parameters/hg_rx_debug
logread -f | grep HG_RX
# 定位结束后关闭逐包日志：
echo 0 > /sys/module/mt_wifi/parameters/hg_rx_debug
```

`hg_npu_debug` 仅控制未来 NPU bridge 的丢弃日志；当前没有调用 bridge 的
硬件后端，普通流量不会增加该计数。需要检查 AP 构造能力时可临时开启
`hg_bw_beacon_debug`，完成后写回 0。三个 debug 参数均默认关闭，只有实际
包含新代码的运行模块才会出现对应 sysfs 文件；不能用写配置文件替代更新驱动。

本次实机约 4 秒被动样本中，`rai0.rx_errors` 从 117173 增至 117259，
`ra0` 的错误及丢弃计数未变。厂商 AP 统计将 `rx_errors` 映射到每个 BSS 的
`RxErrorCount`，该计数包含软件数据路径丢弃及安全错误，不能直接解释为空口
CRC 错误，也不能归因于尚未接通的 WLAN NPU。019 用于下一版驱动继续分类。
当时 5GHz 客户端为 HE160、信号约 -52 dBm，PHY 收/发速率约 1729/2161
Mbit/s；这不是实际传输吞吐，也不证明错误计数已修复。

默认静默：`hg_bw_debug`、`hg_bw_beacon_debug`、`hg_mlme_debug`、
`hg_rx_debug`、`hg_npu_debug` 均为 0。只有显式查询状态或手动打开开关时
才输出对应诊断；安装包不启用开机摘要，不改写常规内核日志级别。

在路由器执行下列脚本，或从构建仓库通过现有 SSH 连接传入：

```sh
sh scripts/hg-wifi-offload-preflight.sh
# ssh <现有连接选项> root@<HG地址> sh -s < scripts/hg-wifi-offload-preflight.sh
python3 tests/test-hg-wifi-offload-preflight.py
python3 tests/test-hg-wifi-offload-diag.py
python3 tests/test-mtwifi-npu-rx.py
python3 tests/test-mtwifi-npu-tx.py
python3 tests/test-mtwifi-npu-backend.py
python3 tests/test-mtwifi-npu-bridge.py /path/to/mt79xx_20250408-705eb4.tar.xz
python3 tests/test-mt7916-npu-firmware.py
python3 tests/test-mtwifi-legacy-offload-isolation.py /path/to/mt79xx_20250408-705eb4.tar.xz
python3 scripts/check-mt7916-npu-firmware.py \
  local_packages/airoha-en7581-mt7916-npu-firmware/files/en7581_MT7916_npu_rv32.bin \
  local_packages/airoha-en7581-mt7916-npu-firmware/files/en7581_MT7916_npu_data.bin
# 最后一条诊断命令返回 2：尚不满足完整卸载的固件验收条件。
```

脚本只读设备树、模块目录、固件文件是否存在及 IRQ 名称，不读取原始 MMIO，
不查询或改变 DMA 队列，不输出密码。`result=not_verified` 是有意保守的结果；
即使固件和 IRQ 全部存在，也不能仅据此报告加速成功。

完整数据面验收必须包含：

- 同位置、同客户端的有线到 WiFi 与反向 iperf3，IPv4/IPv6 各方向对照。
- WLAN 专属 NPU 计数和对应 PPE 流绑定一起增长；不能仅看有线 PPE bind 数。
- CPU/softirq 与吞吐对照、回退模式可用，不能用最大 PHY 速率代替吞吐。
- 客户端重连、重密钥、双频同时工作、WLAN restart、卸载模块/复位后无残留流。
- VLAN/PPPoE、广播/组播、EAPOL 与控制帧保留软件路径。
- 长时间压测无 buffer/token 泄漏、重复释放、DMA/IOMMU 错误或吞吐停滞。

本次没有完成上述数据面验收，没有刷入实验内核，也没有宣称硬件加速已生效。


## 编译验证与限制

本次接收传输模块和包含 016 的完整厂商模块均使用 ARM64 Linux 6.18.71
准备好的头文件作编译检查。缺少目标 OpenWrt `Module.symvers`，因此独立检查
使用 `KBUILD_MODPOST_WARN=1`；此结果不是完整固件构建或可加载模块的兼容性证明。
不得将独立检查生成的 `.ko` 直接安装到路由器。

在完整 OpenWrt 构建中，显式选择
`CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT=y` 后，软件包会一并编译实验模块；
默认配置不包含它。该选项只控制编译，不是 NPU 加速使能选项。
正常驱动只增加受限接收入口及逐包 BA 标记，不接管普通 PCI RX/TX 队列。
