# HG NPU/PPE 验证记录（2027-01-02）

本次仅完成源码、模型和模块编译检查，未完成完整 OpenWrt 固件构建及实机验收。
默认普通构建不启用实验 NPU；用 `HG_NPU_TRANSPORT=1 bash build.sh` 同时选择
驱动、helper、匹配 RV32 固件和板级固件名。云端手动构建可选择 `npu_transport`。

| 检查 | 结果与边界 |
|---|---|
| 固定源 OpenNPU RV32 源码构建 | 通过，固定提交 `7d2e33b7795106561066906ac3e299ab6791ff1b`，补丁 001–003 零 fuzz |
| `hg_mtwifi_npu_rx.ko` | Linux 6.18.71 准备树，W=1 / KCFLAGS=-Werror 编译链接通过 |
| `mt_wifi.ko` | 同一准备树，开启 HG backend / MAP R2，编译链接通过 |
| `airoha_ppe.o` | Linux 6.18.71 准备树，新增关闭门控代码单对象编译通过 |
| 模块符号检查 | 准备树缺目标 Module.symvers；modpost 使用警告模式，不是完整目标构建 |
| PPE 协议和内存 | 实际 C 代码测试通过，覆盖 ingress/真实 TX-free/回送/排空/不确定 DMA 保留 |
| 固件 / router | 未安装测试模块或新 NPU 固件，未刷机；不能据此宣称硬件加速生效 |

`tests/test-mtwifi-npu-ppe.py` 注入 DMA 分配失败，验证 skb 所有权、满队列、
非法 consumer、station 失效、单调 fence、completion 溢出和模块引用。
`tests/test-mtwifi-opennpu-ppe.py` 执行实际固件 C，覆盖双频、高位硬件 BSS、
TDMA 背压、未命中回送、真实 MAC completion、重复事件、CPU 回退、指针撤销，
以及发布后不确定错误不能回收载荷。
`tests/test-airoha-ppe-wlan-gate.py` 执行新增内核函数，覆盖不同 entry 格式、
L4 / L2 leaf 失效、保留重用的有线 entry、SRAM 超时与迭代器错误。
`tests/test-mtwifi-ppe-packet.py` 在 ASan/UBSan 下检查所有短前缀与 20 万随机头。

另通过 RX/TX/backend、握手、WFDMA、route、lifecycle、固件 TX/RX、并发 CPU
回退、完整驱动补丁链 TX-free/bridge、默认 WHNAT 隔离、运行时兼容、诊断、
固件识别及增量缓存测试。执行命令见 NPU-BACKEND.md，各测试可独立重现。

本地 RV32 产物（不纳入 Git）：

- code SHA256：`dece45970666939a219472693ed33a26aa11cd5390e90956cc4d67b2b5d89b3d`
- data SHA256：`1e4a7cdbac8cad2895b779e5dce38df35519e48fcc57d4ee582347d38859e738`

实机验收必须核对当前构建 manifest 的 hash，而非仅核对版本字符串。需验证
双频双向吞吐、CPU 与 PPE 计数、重连/重密钥、关闭重开、异常复位、普通
回退、管理帧、PON/有线 PPE；WiFi RX 安全/BA 仍由原厂 CPU 路径执行。

## 云端补丁冲突修复

云端运行 `53292752898` 在内核 prepare 阶段失败，原因是 932 来自未叠加完整
Airoha 补丁的准备树，未兼容 930 增加的原生 L2B `commit:` 分支。此失败发生于
驱动编译之前，原有单对象编译不能覆盖补丁组合问题。

修正 932 后，以 CI 固定 OpenWrt 提交为来源，叠加 PON/HG 补丁，对原始
Linux 6.18.71 的相关源码重放 79 个 Airoha 补丁，通过零 fuzz 检查；932 不需要
行号偏移。旧 932 在同一回归用例中失败。修正版 PPE 对象已结合该完整 Airoha
栈及 CI 的 netdev_from_priv / bitfield backport 编译通过。

同时区分软件 bridge 模板与 AN7581 硬件 L2B 的 IB2 偏移，覆盖无线目的项
识别、禁止新绑定和关闭时失效；保留有线项及 mailbox 失败后的所有权。

复现补丁组合验证（不会修改输入树）：

```sh
python3 tests/test-airoha-ppe-patch-stack.py /path/to/pristine/linux-6.18.71 /path/to/openwrt-git
python3 tests/test-airoha-ppe-wlan-gate.py
```

OpenWrt Git 仓库需包含 CI 固定提交 `218fac3ebf7d68c9277de724252215edafa3085f`。
完整固件构建和实机验收仍需以修复后的云端结果为准。

## OpenNPU 源站连接重置

上游 `sirherobrine23.com.br` 的 TLS 连接可能被重置。固件包现随仓库提供固定
提交的未修改源码归档（255348 字节），用标准 `file://` 源地址复制到 `dl`。
归档 SHA256 为 `6f5f59fb56b7f334dbd3224277db34607bb8bc9783f2219309e5724f16067bd0`；
`build.py` 继续检查全部 154 个文件，既不忽略证书也不跟随远端最新版。

已通过真实 OpenWrt `download.pl` 的离线复制、缓存命中及坏缓存拒绝测试；
归档可从固定 Git 提交重复导出，字节一致。从此归档重编译的两个 RV32 固件
与之前验证过的产物逐字节一致。CI 在构建前检查归档及逐文件 hash。

```sh
python3 tests/test-hg-opennpu-source.py
python3 tests/test-hg-opennpu-source.py --openwrt /path/to/openwrt-with-host-mkhash
```
