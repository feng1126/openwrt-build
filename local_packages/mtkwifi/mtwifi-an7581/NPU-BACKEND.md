# MT7916 后端调度与驱动接入

当前 r11 实验实现已把 RX/TX 库接到真实的 Linux IRQ/NAPI/MMIO 调度代码
`experimental/airoha-rx/hg_npu_backend.c`。这不是模拟运行时后端，但测试环境的
IRQ、NAPI 和寄存器原语是模拟的；**还没有厂商驱动调用者、固件握手或实际
WFDMA 接管**，完整卸载仍未启用。实验构建选项默认关闭，不自动加载。
没有在 `10.10.10.25` 上加载这个头文件编译环境产生的模块或改写寄存器。

后续按最新 mt76 增加了 provider-aware 的 `hg_npu_backend_attach()` 与真正
stop 命令的固件核对，见 [MT76-NPU-COMPARISON.md](MT76-NPU-COMPARISON.md)。
attach 只完成 provider 和内存准备，没有被厂商驱动调用，不代表后端已激活。

## 调度层已实现什么

- 每个实际硬件频段一个 backend，拥有 RX512/TX1024 队列、独立 dummy netdev
  和 NAPI。共享 IRQ 只处理自己的 bit，不确认另一频段的待处理中断。
- NAPI 按 RX 预算轮询；完成后重新开 IRQ，并非消耗式检查已经完整到达的
  描述符链，避免 rearm 窗口丢失唤醒。分片尚未齐全不反复空轮询。
- TX 通过独立延迟工作调度 NAPI 检查 host 消费索引，即使没有业务 RX 或后续
  TX 提交，最后一批描述符仍继续检查，每轮最多 64 个。载荷和 skb 还要等待
  独立的真实 TX-free token 事件，不能仅凭消费索引释放。
  这是调度正确性原型，尚未验证真实吞吐、延迟和轮询周期的性能。
- TX 门铃写失败发生在接管 skb 之后，不交还该包，不释放 DMA；记录首个
  IO/协议错误并尝试屏蔽自身中断，等待上层处理和实际停止确认。持续 MMIO
  故障时不能保证屏蔽写入成功，更不能据此释放 DMA。
- pause 与 submit 串行，阻止新的提交；同步 IRQ、NAPI、poll 完成后的 rearm
  尾部和延迟工作。**pause 不停止硬件 DMA，不释放 ring，也不解除模块引用**。
  它只同步自身 NPU RX IRQ/NAPI；接入层还须同步厂商 PCI TX-free 事件路径，
  确保其不再调用 `hg_npu_backend_tx_done()`，再 mark_quiesced/free。
- `mark_quiesced` 必须在 pause 之后、外部证实 DMA 和 host buffer 读取结束后
  调用。此 API 本身不验证硬件停止证明。调用方不得用成功应答或软件布尔值
  替代这个前提。活跃/仅 pause 的 backend 拒绝 free。

## 寄存器角色已经核对

以下均为 NPU regmap 的偏移，**不是可直接给 devmem 使用的物理地址**。
WLAN 基址为 `0x30d000`；band 为实际硬件频段 0/1。

| 操作 | band0 相对 WLAN 基址 | band1 相对 WLAN 基址 |
|---|---:|---:|
| RX 描述符基址（由将来的硬件初始化写） | 0x180 | 0x190 |
| RX 消费索引，host 写 | 0x18c | 0x19c |
| TX 描述符基址（由将来的硬件初始化写） | 0x0a0 | 0x0b0 |
| TX 生产索引，host 写 | 0x0a8 | 0x0b8 |
| TX 完成消费索引，host 读 | 0x0ac | 0x0bc |
| RX 中断 mask 寄存器 | 0x034 | 0x038 |
| 状态/确认寄存器中的所属 bit | 16 | 17 |

共享状态/确认寄存器位于 `0x030`，写 1 清除对应 bit。SDK 与主线 Airoha 对
CPU/DMA 索引的命名相反，但上述操作角色一致。调度层不写描述符基址和 ring
size，不代替固件初始化或 WFDMA 所有权切换。

本次也只读核对了运行中的 r10：主 HIF `0001:01:00.0` 的 `airoha,npu`
phandle 与已绑定的 `npu@1e900000` 一致（值 52），主 HIF 的 `airoha,eth`
属性存在。NPU 有 15 个中断描述，其中 WLAN RX 两项为 DT GIC SPI 118/119，
flags=4。**这些不是 Linux IRQ 编号**；接入必须取 `npu->irqs[band]`，不能
使用 WiFi PCI MSI 的 19/29，也不能直接把 118/119 传给 request_irq。
实机仍选择通用固件，WLAN NPU IRQ handler 数为 0；新模块尚未加载。

## 如何从厂商驱动接通

接入顺序必须是下面几步；目前尚未实现其中的硬件协议步骤，不能跳过：

1. **先验证固件及停止/复位协议。** 当前运行的是通用 NPU 固件，不能直接
   调用这个 legacy MT7916 调度层。现有 MT7916 固件的命令 2/13/27 也不能
   证明停止；代码必须先完成匹配与停止流程才能发布队列地址。
2. **获取正确 provider。** 从 MT7916 主 HIF 的 PCI device 调用
   `airoha_npu_get()` 并持有到 backend free 之后。HG5585F 的主 HIF 是 PCIe1
   `14c3:7906`，现有板级 DTS 已在该节点配置 `airoha,npu` 和 `airoha,eth`。
   PCIe0 的 `14c3:790a` 是辅助 HIF，不能按枚举顺序把它当主设备，也不应
   再创建一套独立双频 offload 所有者。
   新 attach API 可代为获取 NPU/PPE、校验主 HIF、按 npu->dev/regmap/IRQ
   分配，失败自动回滚，成功持有引用至 free；调用方不额外 put 这些引用。
   原始 alloc API 的 provider 仍由调用方持有。
3. **构造两个频段上下文。** 每个 `hg_mtwifi_rx_context` 保留 adapter 和真实
   `band`，生命周期覆盖 pause/free。receive 回调设为
   `hg_mtwifi_npu_receive`；是否 `reordered` 必须来自实际固件逐包/协议语义，
   默认不能为了提速就假定已经完成 BA 重排。
4. **分配、arm，再初始化硬件。** 调用 `hg_npu_backend_alloc(npu->dev,
   npu->regmap, npu->irqs[band], band, ...)`，获取 layout。alloc 不触碰硬件。
   只有协议和频段所有权确认后才 arm；arm 先 pin 内存和模块、注册 IRQ/NAPI，
   成功后硬件初始化才可发布 layout。接着完成 mailbox、RX/TX ring、PCIe/HIF
   地址、packet/BA pool 配置与 WFDMA 接管，最后 `hg_npu_backend_run()`。
   run 的首次 NAPI 轮询会处理开中断前已到达的包。
5. **按包处理 TX 元数据与所有权。** 在
   `mtf_write_txp_info_by_host()` / `mtf_write_txp_info_by_wa()` 映射 host DMA、
   分配 host token **之前**决定路径。必须核对固件生成/重写的 TXP buffer
   地址及 token，构造适合 NPU 的 76 字节元数据，再调用
   `hg_npu_backend_submit()`。不能把已有主机 token 所有权的 skb 再交给 NPU，
   也不能用 SDK 宏全局跳过管理帧和软件路径的完成处理。
6. **最后接 PPE。** 首先验证 host→NPU TX 和 NPU→vendor RX，以及双频并行、
   重连、重密钥、复位和关闭。然后才注册 station/WCID 无线出口和 flowtable；
   开始关闭前先撤销这些流，不得提前发布 `NETIF_F_HW_TC`。

编译依赖也已调整：启用实验选项时先编译 helper，将它的 `Module.symvers`
经 `KBUILD_EXTRA_SYMBOLS` 交给厂商模块，再编译厂商驱动，便于后续直接引用
backend 导出函数。选项未设置或显式为 n 时，不传该符号表、不编译 helper；
仅精确为 y 才编译并打包。后续厂商补丁
仍必须对这些引用做条件编译，不能让普通固件依赖未安装的实验模块。

特别注意：submit 失败保留 skb **不代表可以直接回退原 PCI data ring**。
若该 ring 已归 NPU，CPU 与 NPU 同时推进其索引会破坏队列。需先建立独立且
经过验证的 host slow-path ring，或由驱动进行背压/有界重试；管理/事件帧仍
保留各自已确认的主机队列。这个问题必须与 TXWI/token 适配一起解决。

当前 mt76 的 MT7992 初始化还会使用命令 32（TX_BUF_CHECK_ADDR）及 HW-RRO
专用内存布局；旧 SDK 的 SET_WAIT 列表只到命令 29。不能仅补齐同名 reserved
memory 就照搬 `airoha_npu_wlan_init_reserved_memory()`。

## 生命周期与错误后处理

```mermaid
stateDiagram-v2
    [*] --> Allocated: alloc（无 MMIO）
    Allocated --> Armed: arm（发布硬件地址之前）
    Armed --> Running: 外部初始化硬件后 run
    Armed --> Paused: pause
    Running --> Paused: 撤销流后 pause
    Paused --> Quiesced: 外部证实硬件停止后 mark_quiesced
    Quiesced --> [*]: free
    Allocated --> [*]: free
```

若在地址发布之后出错，保持 ring 和模块存活；先 pause，再完成已验证的硬件
停止/复位，然后 mark_quiesced/free。不能把握手超时、IRQ 屏蔽、NAPI disable
或模块参数关闭当作 DMA 停止。一次 backend 不支持原地恢复和重新 run，重启
使用全新队列/索引，避免上一代完成事件污染新队列。

锁顺序为 submit → TX → IRQ，RX 消费通知为 RX → IRQ；IRQ 锁内不取 RX/TX
锁。硬 IRQ 仅屏蔽/确认所属事件并调度 NAPI。regmap 必须是非睡眠 MMIO；
adapter、provider 与 callback 生命周期由接入层负责。测试尚不证明真实内核
并发、firmware consumer 发布时序或硬件停止语义正确。

## 已执行的测试

```sh
python3 tests/test-mtwifi-npu-backend.py
python3 tests/test-mtwifi-npu-backend.py \
  --sdk-directory /path/to/pinned/sdk \
  --kernel-tree /path/to/linux-6.18.71
python3 tests/test-mtwifi-npu-rx.py
python3 tests/test-mtwifi-npu-tx.py
```

组合测试执行实际的三个 C 实现，模拟 Linux 原语和 MMIO，覆盖：跨两个 ring
的分配回滚、IRQ/模块 pin 失败回滚、双频共享 IRQ、RX 预算/零预算、分片等待、
rearm 窗口、无 RX 时 TX 完成、非法完成索引、门铃/状态/ACK/重开中断失败，
以及只有 pause 仍拒绝 free 的规则。可选布局测试直接提取固定 SDK 与实际
Airoha 内核驱动的宏进行编译比较，不仅比较手写期望值。

ARM64 Linux 6.18.71 的组合模块编译检查使用准备好的内核头文件，缺少目标
OpenWrt `Module.symvers`，因此使用 `KBUILD_MODPOST_WARN=1`。这是头文件编译
检查，不是完整固件构建或可加载性证明；不把生成的 `.ko` 直接刷入路由器。

TX-free 事件必须按明确的 adapter/token namespace/epoch 分流。不能因为
release_token 返回 ENOENT 就转交另一条释放路径；重复或过期事件应拒绝并计数，
防止旧事件释放已经复用的 token。token 的分区、代际与事件长度检查由厂商
接入层实现，目前没有该调用者。
