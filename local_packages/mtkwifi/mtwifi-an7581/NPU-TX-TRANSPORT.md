# MT7916 TX 主机队列：r11 实现与剩余阻塞

本次实现 `experimental/airoha-rx/hg_npu_tx.c/.h`，补齐此前缺少的独立 TX
主机内存队列和 skb 回收能力。**没有完成硬件后端或启用 WLAN NPU/PPE**。
它与现有 RX 库一起编入实验模块 `hg_mtwifi_npu_rx.ko`，保留原模块名和构建
选项 `CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT`，默认关闭，不自动加载。
没有改动当前工作的 PCI TX/RX 路径、token 分配或完成事件处理。

## 为什么没有直接复制 SDK 发送钩子

固定源码版本见 `experimental/airoha-rx/references.json`：

- SDK `hostadpt_tx_handler()` 的 NULL/device 失败返回与正常成功均可为 0，
  满队列/无效频段又会释放 skb 后返回负值，调用方难以判断是否还持有该包。
- SDK `cmm_mac_pci.c` 在没有 `toHostadptPktHandle_hook` 或长度条件不满足时，
  也可能直接返回而不提交正常 PCI ring。
- SDK `token_tx_enq()` 用编译宏全局返回 0，`mtf_v3_txdone_handle()` 全局跳过
  正常完成处理。这不能用于同时保留主机路径、管理帧与失败回退的实现。

新队列将所有权约定改为：**submit 返回 0 才接管 skb；任何负值均由调用方
继续持有，库不会释放或修改 skb**。支持非线性 skb，使用私有 coherent
缓冲区复制载荷；不把内核指针交给固件，也不使用固件写回的地址释放内存。
这是用于协议和生命周期验证的复制路径，不是零拷贝吞吐优化。

后续核对通用固件与 mt76 后已修正回收模型：host 消费索引不代表载荷已读完。
现在分别跟踪 host 消费与真实 TX-free token，两者都完成才释放和复用载荷。

## 已实现的行为

- 208 字节 SDK TX 描述符，vendor 偏移 16，预留字段保持 0；仅接受厂商
  MT7916 入口使用的 76 字节元数据，剩余 192 字节 vendor 区清零。
- LEN 为 13 位：拒绝空包、短于以太网头的包、超出配置容量或 8191 的长度；
  不静默截断长度或元数据。
- 描述符与载荷 DMA 地址检查整个分配范围均在 32 位内；任一步失败完整回滚。
  DMA device 必须是后端确认的实际 NPU DMA device。
- 描述符内容先写入，DMA 写屏障后发布 DONE，再用屏障与通知发布 producer
  索引。保留 SDK 的五个 guard slot，队列满返回 `-ENOSPC`，不吞掉 skb。
- 完成路径校验 consumer 范围及其距本地 tail 的距离不超过待消费描述符数量，
  支持 wrap 和预算；拒绝明显超前的索引。共享描述符的地址、长度、reserved
  均不参与 host 释放。仅靠模索引不能辨别所有陈旧同值索引，后端必须保证
  寄存器读取和队列 epoch 正确，不能把这个范围校验称为固件验证。
- host 消费只回收描述符；匹配 TX-free token 事件也到达后才释放 skb、允许
  复用 coherent 载荷槽位。两者可任意先后到达；只有一个信号时继续持有。
  头部槽位仍被占用时背压，不覆盖载荷。
- 元数据 offset 34/35 携带 little-endian host token，拒绝重复活跃 token。
  `hg_npu_tx_release_token()` / `hg_npu_backend_tx_done()` 只接受上层已验证
  adapter、namespace 与队列 epoch 的真实 TX-free 事件。有界遍历为正确性
  原型，尚未做高包速率索引优化。
- `completed` 表示 host 描述符消费；`released` 表示正常释放；`outstanding`
  表示仍持有的 skb。它们都不是无线 ACK 或吞吐统计。
- 活跃队列持有模块引用并拒绝 free；只有证实 DMA 停止、同步 IRQ/NAPI 与
  调用方后，才能 mark_quiesced、终止未完成 skb 并释放内存。一次队列只启动
  一次，重启须新建队列，不能复用陈旧索引。超时不构成停止证明。

submit/complete 使用 BH 锁，只从进程或 softirq/NAPI 调用。硬 IRQ 只调度
NAPI，不直接调用它们。生命周期、layout 与 free 由后端串行化。
notify 回调必须预先建立可用的通知通路，不能睡眠或重入；DONE 发布之后不能
因 doorbell 故障就将 skb 交还调用方或释放仍可能被 DMA 读取的缓冲区。

## 实际集成还缺少什么

1. **匹配固件和可靠停止流程**。已知固件的命令 2、13、27 应答不能证明
   WLAN DMA 静止；SDK `hostadpExit()` 仅撤销 IRQ/钩子，没有释放 DMA 队列，
   也没有给出可直接复用的安全停止证明。见 `AIROHA-OFFLOAD.md`。
2. **硬件初始化及驱动挂接**。后续已实现 RX/TX 的 IRQ/NAPI 调度，见
   [NPU-BACKEND.md](NPU-BACKEND.md)。仍需 adapter 生命周期、PCIe/HIF 频段
   映射、固件握手、RX/TX ring 发布和复位协议，再挂接该调度层。
3. **厂商 TXWI/TXP 和 token 适配**。当前 7.6.7.3 的
   `mtf_write_txp_info_by_host()`、`mtf_write_txp_info_by_wa()` 会映射 payload
   并分配主机 token。不能把它们产生的已有主机 DMA 指针/token 原样当成新的
   NPU 元数据。必须核对固件重写哪些字段，按包选择所有权路径，在接管前完成
   决策，并将真实 TX-free token 事件接到新的完成入口；仅轮询消费索引不够。
   拒绝时保留 skb，走已验证的独立主机路径或背压重试。不得同时由 CPU
   和 NPU 操作同一 data ring。管理帧、EAPOL、特殊包保留已确认的主机路径。
4. **PPE 流表**。以上数据面全部就绪后，才注册无线出口与 flowtable；站点
   断连/重密钥/禁用无线时先撤销流，再停止 DMA。不能提前发布 HW_TC 能力。

本地 Linux 6.18.71 的 `mt76_npu_init()` 明确仅支持 MT7992，并设置
`MT76_HWRRO_V3_1`。Airoha `wlan_init_reserved_memory` 要求 `tx-bufid`、
`pkt`、`tx-pkt` 预留区；当前设备树只有 `binary`。这些是当前 mt76 协议的
依赖，不能为了通过检查给 MT7916 任意分配同名区域并强行调用初始化。

## 验证与限制

```sh
python3 tests/test-mtwifi-npu-tx.py
# 可选：以固定 SHA256 的原 SDK 头文件复核 TX bitfield 的实际布局
python3 tests/test-mtwifi-npu-tx.py --sdk-header /path/to/npu_host_adpt.h
python3 tests/test-mtwifi-npu-rx.py
```

TX 测试执行真实实现，模拟的仅为 Linux 分配、DMA、锁和 skb 原语。
ASan/UBSan 下验证分配失败逐点回滚、32 位地址越界、非线性载荷、元数据/包长
边界、队列满、失败保留所有权、索引越界/超前、预算/wrap、重复完成和停止
回收、两个完成信号任意先后、缺少 TX-free 不复用载荷、重复/未知 token、
活跃 token 冲突。确定性模型检查数千个 skb 均恰好释放一次。

RX/TX 组合模块通过 ARM64 Linux 6.18.71 头文件编译检查。与此前相同，此
独立环境没有目标 OpenWrt `Module.symvers`，使用 `KBUILD_MODPOST_WARN=1`；
这不是完整固件构建或模块可加载性证明，不把该 `.ko` 安装到实机。
没有做实机 NPU 队列接管、固件切换或吞吐验收，当前加速状态仍是 disabled。
