# 通用 Airoha NPU 与 mt76：MT7916 mt_wifi 适配结论

2027-01-02 重新读取了上游
[通用层](https://github.com/openwrt/mt76/blob/master/npu.c)、
[芯片初始化/停止层](https://github.com/openwrt/mt76/blob/master/mt7996/npu.c)、
[token 分配](https://github.com/openwrt/mt76/blob/master/tx.c) 和
[MT7996 TX 路径](https://github.com/openwrt/mt76/blob/master/mt7996/mac.c)。

**修正此前范围：**准备好的本地 Linux 6.18.71 源码有“仅 MT7992”的 guard；
最新上游通用层已移除它，芯片层包含 MT7992 和 MT7996 分支。不能用本地旧
guard 推导通用固件只支持一个芯片；也不能因为取消 guard，就推导 MT7916
已获得描述符、初始化、HW-RRO 和 token 支持。

## 通用核心如何与 mt76 配合

1. `mt76_npu_init()` 从 PCI device 的 DT phandle 获取 NPU 与 PPE 引用，
   初始化保留内存，将 DMA device 设为 NPU device，再以 RCU 发布 provider。
   失败按反向顺序释放。
2. 芯片层按型号配置 PCIe/WFDMA 地址、描述符数量、RX/RRO ring、TX ring、
   TX-free 事件与 packet pool；从固件获取部分 ring 地址并写回芯片。
   通用 provider 不替 WiFi 驱动完成这些工作。
3. host ring、IRQ/NAPI、page pool 和 DMA 生命周期承接异常/管理路径。
4. 芯片层将 `token_start` 设为硬件保留 token 数；上游 MT7996 的该常量为
   8192。主机 token 从该起点分配，软件发送仍有正常完成/释放；不是全局跳过
   token 和 TX done。MT7916 的容量、位宽与分频段布局不能照抄这个数。
5. 有效 NPU reason/hash 才触发 PPE 流学习，并与 station/WCID、无线出口和
   flowtable 配合。不能给普通 PCI RX 伪造 FOE 索引，或提前发布 HW_TC。
6. `mt7996_npu_hw_stop()` 发 SET24、selector=4，轮询 GET0、selector=3
   直到状态 0，再发 SET24、selector=6。超时返回错误；芯片复位层配合 DMA
   同步与重新初始化，而非只关日志或 IRQ。

本地 OpenWrt 的 MT7992 DTS 选择 `en7581_npu_*.bin`，MT7996 选择专用变体，
并配置 WLAN 保留内存。“通用核心/文件名”不等于微码自动理解所有 TXWI/RRO。

## 已移入当前实验代码的机制

| mt76 机制 | 当前实现 |
|---|---|
| NPU/PPE 引用与回滚 | `hg_npu_backend_attach()` 校验 MT7916 主 HIF，持有两类 provider 至 free；不初始化固件或 DMA |
| 正确 DMA device | attach 使用 `npu->dev` 分配 RX/TX coherent 内存，不冒用 HIF device |
| IRQ/NAPI | 按实际频段使用 `npu->irqs[band]`，确认自身 bit，支持预算与 rearm 检查 |
| TX 内存所有权 | 提交成功才接管 skb；host 消费与真实 TX-free token 都完成后才释放和复用载荷，停止后终止，错误时保留 DMA |
| 编译依赖 | helper 先编译，厂商模块经 `KBUILD_EXTRA_SYMBOLS` 引用；单独调用模块已验证符号解析 |
| 停止协议兼容性 | 检查器新增 mt76 真正使用的 SET24/GET0 序列，区分无效应答与通用固件实现 |

通用固件的 host TX 处理在 `0x7342` 保存载荷地址，拷贝 76 字节元数据并读取
offset 34 的 token，随后 host 消费索引就会推进。它不保证此刻后续载荷读取
已经结束。因此本次修正了此前的回收模型：host 消费与真实 TX-free 分别计数，
两个条件都满足才释放 skb、允许复用 coherent 载荷槽位。只来一个完成信号时
继续持有；缺少 TX-free 事件就背压。该修复不代表已经接通厂商事件路由。

attach 对 NULL/错误 provider、无效 WLAN IRQ、分配失败均会回滚已获取资源。
辅助 HIF `14c3:790a` 不创建第二套控制器。**厂商驱动尚无 attach/arm/run 调用者，
所以正常 WiFi 不会自动接管队列或获得硬件加速。**

## 固件核对出的实质差异

本地通用文件与本次实机所选文件的 SHA256 相同（不是直接读取执行内存）：

```text
code 6e7b9cb9769398d5c0a603d758626719ee83610e0dd2a5bc0b66258e2ad1057f
data 0e742e7bef0d8f4c1537d7c17de9b601274e42b18660dfde6deba81ac395c761
```

以下为文件偏移，不是 host MMIO 地址：

| 检查项 | 通用 7.3 文件 | 旧 MT7916 文件及三个本地修补版本 |
|---|---|---|
| SET24 | `0xe9c8` → `0x629c`，有 selector 跳转表 | `0xa088` → `0x976c`，打印不支持后返回成功 |
| selector 4/6 | 分别进入 `0x6436` / `0x62ba`，有实际状态/MMIO 操作 | 不实现该 selector 行为 |
| GET0 | `0xed54` → `0x5b1c`，selector 3 读取两个状态并 OR | `0xa396` → `0x93b4`，打印后固定返回 0 |
| MT7916 数据面 | **未验证**，不能据此初始化 MT7916 ring | 有旧数据路径，但没有上述可验证停止协议 |

旧 MT7916 固件若照抄 mt76 stop，会得到“请求成功、状态 0、结束成功”，却未
执行相应停止逻辑。检查器现在显式覆盖该误判。通用固件则报告
`unverified_mt7916_datapath`，不再将它归为未知文件，也不把 stop ABI 存在
当成 MT7916 兼容性证明；两类结果都保持 `full_offload_ready=false`。

## MT7916 参考与本次接入

参考固定到 [mt76 MT7915/MT7916 RX 分支](https://github.com/Sirherobrine23/mt76/blob/7e8c58b523fb4403520b5d15f93bc5a2ddc75e8a/mt7915/npu.c)
及 [OpenNPU 源码](https://sirherobrine23.com.br/airoha/OpenNPU/src/commit/7d2e33b7795106561066906ac3e299ab6791ff1b)。
前者只提供 RX，入口限定 EN7523 PCIe 控制器，且缺排空 ABI 时保留已发布 DMA；
不能直接套到 HG5585 的 AN7581。后者原始 AN7581/MT7916 配置没有 NPU WiFi TX，
命令 2 对此平台也未提供可验证 STOP。这次通过源码补丁新增 HG 私有握手、
页面表、TX 配置和任务边界停止，没有把旧成功应答当作实现。

当前新增的原厂调用者、WFDMA 接管、token 分区、匹配固件、CPU 回退与关闭
流程见 [NPU-BACKEND.md](NPU-BACKEND.md)。默认普通构建保持 PCI 路径；
`HG_NPU_TRANSPORT=1 bash build.sh` 选择整套实验接入。

这些改动补齐 transport 的代码路径，**实机和完整目标固件构建仍待验收**。
PPE 无线出口、真实 hash/reason 流表学习及 HW_TC 已接入实验路径；详见 NPU-BACKEND.md。
无线 RX 保留原厂安全和 BA，之后通过 NPU/TDMA 进入 PPE；反向直接到 WFDMA。
当前仍需完整目标固件构建及实机验收，不从普通 PCI RX 伪造 FOE 索引。
新固件继续报告 `full_offload_ready=false`，不能将源码编译或模拟测试解释为
硬件转发验证。未知二进制也不会仅因文件名匹配而被固件检查器判为兼容。
