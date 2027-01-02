# HG5585F MT7916 NPU 与 PPE 无线接入

本次补齐了匹配固件的握手、双 HIF WFDMA 接管和 TX token 分流，以及原厂
驱动的启动、关闭、异常隔离和 CPU 回退调用点。代码为实验实现，**尚未完成
目标固件构建和实机验收**。不能把离线测试、模块头文件编译或中断注册，解释
为路由器已启用硬件加速。

本实现增加双向 PPE 转发、station 无线出口注册和 `NETIF_F_HW_TC`。
状态输出 `ppe_flows=experimental`，并提供独立的 `stage=ppe` 计数。只有刷入后
确认硬件流表、双向计数和 CPU/吞吐变化，才能判断实际是否生效。

## 构建

```sh
HG_NPU_TRANSPORT=1 bash build.sh
```

普通 `bash build.sh` 默认 `HG_NPU_TRANSPORT=0`，保留普通 PCI WiFi 路径。
开关为 1 时，脚本同时选择 helper、匹配 OpenNPU 包和板级 `firmware-name`。
不会覆盖通用有线 NPU 固件文件。没有匹配固件时，驱动在发布 DMA 地址之前
退回普通 PCI；发布地址之后失败则隔离设备，要求重启，不能直接回退。

RV32 编译器优先使用 `HG_NPU_CROSS_COMPILE` 或 PATH 中的裸机 RISC-V GCC。
缺少编译器时，脚本在 `dl/hg-rv32` 解包固定 SHA256 的 Debian arm64/amd64
工具，不需要 root。需要主机已有其运行库和 `dpkg-deb`。选择 RV32 `libgcc`
时验证 ELF 位宽、字节序和机器类型，避免 GNU multilib 错选 RV64。

OpenNPU 固定源提交为 `7d2e33b7795106561066906ac3e299ab6791ff1b`，全部源文件
由 `source-sha256.json` 再校验；只从固定 Git archive 或校验通过的导出构建，
不使用工作树里的旧对象。固定源码以约 250 KiB 的未修改归档随固件包提供，
OpenWrt 通过 `file://` 复制到 `dl` 缓存并验证 `PKG_HASH`，无需连接 OpenNPU
源站；归档含 LICENSE 和完整 154 文件，可用 `scripts/package-hg-opennpu-source.py`
从固定 Git 提交重建。固件补丁、C 文件、共享 ABI 都纳入包依赖和输出
manifest。驱动和固件使用同一 ABI 头文件，增量构建也会更新这些输入。

输出安装路径：

- `/lib/firmware/airoha/hg_mt7916_npu_rv32.bin`
- `/lib/firmware/airoha/hg_mt7916_npu_data.bin`
- `/usr/share/hg-npu/firmware-build.json`

manifest 的 `full_offload_ready=false` 保留到实机验收完成。共享 NPU 固件也
承担有线功能，刷机验收应具备串口或现场恢复条件。

## 实现对应关系

| 部分 | 文件 |
|---|---|
| 固件身份、epoch、worker ACK、启动/停止 | `experimental/airoha-rx/hg_npu_fw.c`、`experimental/opennpu/files/hg_control.c` |
| 实际 HIF 探测、启动/关闭、健康检查、异常隔离 | `experimental/vendor/hg_npu_lifecycle.c` |
| WFDMA 寄存器事务和读回 | `experimental/airoha-rx/hg_npu_wfdma.c` |
| 软件 token 队列分区、RCU TX-free 分流 | `experimental/vendor/hg_npu_port.c`、补丁 026 |
| 原厂初始化、发送、RX、删除 station/更新 key 调用点 | 补丁 027 |
| 私有发送头部、并发 CPU 回退 | 补丁 028 |
| NPU TX 描述符构建、TXP 地址重写 | `experimental/opennpu/files/hg_tx.c` |
| 固件 RX 分片整帧预留、跨核心发布顺序 | `hg_rx.c`、固件补丁 002 |

## 协议与所有权

先发已存在的 GET10，必须得到 `0x48470101`，再访问 HG GET11。后者验证
magic、ABI、型号、boot-ready 和能力位。旧 MT7916 固件的成功应答不能代替
上述身份检查。SET34 创建递增 epoch；旧 epoch 必须已经停止。SET35 携带
实际 BAR/ring、TXWI 布局及保留 token 区间；不使用旧固件的空命令 19–23。

三个 WiFi worker 在完整任务之间确认停止。处于停止状态时 ACK 保持稳定；
重新进入任务前清 ACK、执行 fence 并重读 run。STOP 应答只是接受请求，主机
继续等本 epoch 的三个 worker ACK，不能仅凭 mailbox 成功释放 DMA。

HG5585 主 HIF 是 PCIe1 的 `14c3:7906`，辅助 HIF 是 PCIe0 的 `14c3:790a`。
驱动核对实际 BAR 拓扑、ring band tag 和 ring 所属 HIF，不按枚举序号猜地址。
NPU SRAM 的 PCIe 可见范围为 `0x1e800000..0x1e877fff`；`0x1e900000` 是 CSR，
不能当 RX ring 地址。NPU IRQ 使用 provider 的 Linux IRQ，不使用 DT SPI 数字。

每频段 host RX512、host TX1024；接管的 radio RX1536。先 arm 和 pin，再发布
地址，最后启动固件和 NAPI。原厂 PCI RX 跳过已接管的数据 ring，事件 ring
继续承接 MCU 和 TX-free。不能由 CPU、NPU 同时推进同一个数据 ring。

RX 使用 5600 个独立的 4096-byte coherent 页面和小型地址表，适配 CMA 未启用
的机器，避免依赖约 22 MiB 连续内存。匹配固件明确将 SET8 参数解释为页面
地址表。数据保留原始 RMAC，由原厂路径处理 BA 重排及安全状态；不宣称
NPU 已重排。host ring 发布和内部节点交接加入 RV32 fence，先写完整元数据
再发布 ready。分片先确认整帧加 guard 都有空间，避免发布半帧后堵死主机。

TX token 分区在 START_UP 之前进行，要求原软件队列未使用：

| 频段 | 软件 token | 主机 NPU TX | PPE 直通 TX |
|---|---|---|---|
| 0 | 0–2047 | 2048–3071 | 3072–4095 |
| 1 | 4096–6143 | 6144–7167 | 7168–8191 |

保留 token 的未知/重复完成始终由 NPU 路径消费，不能因 ENOENT 转到软件
队列。ID 和载荷复用必须同时等待 host consumer 和真实 MAC TX-free。
跨 epoch 重启分配全新 host ring；RX ring 不允许原地重新 mark_live。

76-byte 元数据从原厂 TXP 构建逻辑生成，但 NPU 路径不先分配软件 token 或
映射软件 DMA。NPU 私有副本填 token，固件再重写 TXP 的 buffer 数量、地址
和长度，支持原厂 PARSE 与 CTXD_COPY 两种描述符格式。不可接管的帧走独立
CPU ring，不回到 NPU 所有的 TX ring。双频 CPU 回退使用每包私有头部，并和
原 PCI completion/CTXD flush 共用 writer lock；队列满在 token 分配前返回。
HG 模式关闭依赖共享头部的软件 A-MSDU，MAC 的聚合配置保持原逻辑。
独立 CPU ring 的双频硬件行为仍需实机验证。

station 删除和 key 更新前暂停 NPU 新提交、失效 station 模板，并等待固件 PPE
任务边界 fence ACK、host 队列消费及 radio TX
描述符取走，再执行原厂操作。该 fence 不依赖 Linux IRQ、mailbox 或 TX-free，
可用于 BH 关闭的调用点；超时隔离设备，不继续复用旧 WCID 状态。

## PPE 双向路径与边界

`HG_NPU_TRANSPORT=1` 同时构建匹配的 PPE 通道，不需要再设置路由器运行时参数。
还需原有防火墙 flowtable 硬件卸载配置，TC block 注册通过标准 PPE provider。
`ndo_fill_forward_path` 只在匹配固件、通道就绪、终端授权且已有有效原厂 TX
模板时返回无线出口。TC provider 引用保持到全部 netdev 注销，允许关闭时解绑。

WiFi → 有线：原厂驱动先完成安全检查、PN 检查、BA 重排、BSS 转发和 VLAN
策略，再将合格 Ethernet 帧送到独立 ingress 队列。NPU 复制到自己拥有的 RX
页面后才确认主机消费，随后 TDMA → PPE。已绑定流跳过 Linux 三层转发；
**无线接收的链路层处理仍经过 CPU，不是完全零 CPU 的 RX**。

有线 → WiFi：PPE → TDMA RX → NPU 构建原厂 TMAC/TXP → 专属 WFDMA ring。
使用 768 个独立 coherent 载荷缓冲区、两条 128 描述符队列；真实 TX-free 返回
前不会复用载荷。WCID、band、BSS、目的 MAC、模板序列及硬件 PN/序号设置均
需匹配。缓存缺失、优先级不支持或 radio 满则把完整 Ethernet 帧回送原厂
netdev TX，报文已经完成路由/NAT，不再次进入 IP 路由。

当前支持主 AP `ra0` / `rai0` 的已授权普通客户端、单播 IPv4/IPv6 TCP/UDP、
不超过 2048 字节的 Ethernet 帧。VLAN、组播、控制帧、分片、IPv6 扩展头、
非 BE 直通出口、访客/其他 BSS 等走普通路径。保留这些边界避免绕过原厂
隔离/QoS/终端安全策略。新固件不启用旧版固件的 BA 重排与旧无线 TX token API。

PPE 未命中帧携带真实硬件 hash/reason 回到原 wdev，再调用标准 provider 学习；
不会从普通 RMAC 帧编造 FOE ID。PPE 接管 TX 额外计入 AP 软件发送统计，
RX 不重复计数，硬件统计模式也不叠加。

SET36 配置独立 coherent 通道，GET12 查询状态，SET37 分启动、停止新 TDMA RX、
排空后解除地址三个阶段。PPE IRQ95 归还 RX 页面；未命中回送通过专属前缀和
跨核队列，避免 core0/core3 同时写 host ring。AN7581 PCIe0 入站窗口使用自身
MAC + 0x8030，而非旧 SoC 的固定地址；HG 模式不执行未经验证的包级 PCIe 电源门控。

## 关闭与异常

正常关闭先禁止 ingress/新 NPU 提交，并关闭 PPE 无线出口绑定入口、逐项失效
现有无线目的流表。任何 SRAM mailbox 失效错误都会阻止释放。保留事件 IRQ，
排空真实 TX-free、PPE 返回页面和 ingress，停止 TDMA 并清除地址，再等待 worker
停止。之后 pause/synchronize NPU IRQ/NAPI、停止 radio DMA、清掉被接管的
BASE/COUNT。命令和 CPU slow ring 仍供原厂正常关闭使用。最后释放原 PCI IRQ、
排空 tasklet、撤销 RCU route，再 mark_quiesced/free。

任何发布后不确定状态均保留分配和模块引用、清 PCI bus master，并阻止再次
打开。隔离时也不释放原厂 token/ring 内存。异常 SER 复位不能绕过该状态；
需要重新启动设备。健康检查只在进程上下文查询匹配固件和缓存错误，正常
情况下不周期打印日志。HG_BW 等 WiFi 调试仍默认关闭。

## 验证

```sh
python3 tests/test-mtwifi-npu-rx.py
python3 tests/test-mtwifi-npu-tx.py
python3 tests/test-mtwifi-npu-backend.py
python3 tests/test-mtwifi-npu-fw-handshake.py
python3 tests/test-mtwifi-npu-wfdma.py
python3 tests/test-mtwifi-npu-route.py
python3 tests/test-mtwifi-npu-lifecycle.py
python3 tests/test-mtwifi-opennpu-tx.py
python3 tests/test-mtwifi-opennpu-rx.py
python3 tests/test-mtwifi-ppe-packet.py
python3 tests/test-mtwifi-npu-ppe.py
python3 tests/test-mtwifi-opennpu-ppe.py
python3 tests/test-airoha-ppe-wlan-gate.py
python3 tests/test-mtwifi-npu-cpu-fallback.py /path/to/vendor.tar.xz
python3 tests/test-mtwifi-v3-txfree.py /path/to/vendor.tar.xz
```

测试执行实际 C 实现，使用模拟 Linux/MMIO/provider；包含 ASan/UBSan、双线程
CPU 回退、完整分片空位、部分地址发布失败、STOP/idle 超时和隔离不释放。
头文件模块编译缺目标 OpenWrt `Module.symvers`，使用 `KBUILD_MODPOST_WARN=1`；
生成的 `.ko` 不能据此直接加载。RV32 固件构建验证不代表芯片上协议已通过。

实机验收需覆盖双频 RX/TX 计数增长、吞吐与 CPU、管理帧、重连/重密钥、
大包/分片、关闭/重开和异常复位；还需确认有线 PPE/PON 不受共享固件影响。
在完成这些项目之前，不能标记完整硬件卸载可用。
