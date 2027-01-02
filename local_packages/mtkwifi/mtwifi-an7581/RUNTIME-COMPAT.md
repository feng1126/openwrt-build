# HG5585F r9 实机告警与 r10 修复

2027-01-02 保留配置升级后，Linux 6.18.71 的启动日志出现三处 WARN。
当时驱动为 r9，2.4GHz 已有 15 台客户端关联；无线 NPU 卸载未接通。
这些告警不是 NPU 已接管队列或已启用硬件加速的证据。

## netdevice 地址维护

`rai0: Incorrect netdev->dev_addr` 来自 Linux `dev_addr_check()`。
`RtmpOSNetDevAddrSet()` 和 `RtmpOSNetDevAttach()` 直接向只读接口指针
`dev_addr` 指向的内存复制地址，绕过内核维护的影子地址及地址树。

021 将这两处调用改成 `eth_hw_addr_set()`。内核 API 经 `dev_addr_mod()`
同步更新地址、影子值及树结构；MAC 地址内容、接口名及注册分支保持原有逻辑。

## EAPOL 变长尾部声明

两处 FORTIFY 日志分别指向普通 MIC 存储和报文尾部复制，报告单个字段大小为 0。
`KEY_DESCRIPTER.KeyMicAndData[0]` 实际表示分配缓冲区中跟在固定头后的变长尾部，
长度取决于当前模式。022 将其声明为 C 灵活数组 `KeyMicAndData[]`。

验证固定布局仍为：`KEY_INFO` 2 字节、`KEY_DESCRIPTER` 77 字节、
`EAPOL_PACKET` 81 字节，尾部偏移为 81；普通 16 字节和扩展 24 字节 MIC
之后的数据偏移不变。没有关闭 FORTIFY，也没有改变协议计算、分配大小或复制长度。
这项修复不构成对全部报文长度校验的完整审计。

## 临时报文镜像容量

`WPACalculateMIC()` 原来固定分配 512 字节，却把报文声明的整帧长度传给复制
函数；外层报文构造缓冲区上限为 `TX_EAPOL_BUFFER=1500`。023 在复制前核对
非空指针及声明长度，按实际帧长分配镜像，初始化输出指针，并保留 OOM 返回。
计算函数继续接收相同的有效报文字节；没有修改算法实现。

## 短 BAR/BA 控制帧

`dev_rx_ctrl_frm()` 进入 BAR 分支后会读取控制/序列字段，BA 分支也会读取
控制信息及压缩位图，但原入口没有对应的最小长度判断。024 在任何字段读取前
拒绝短于 FC、20 字节 BAR 或 28 字节压缩 BA 的帧，并只释放一次包。
实验 NPU RMAC 校验器同步修正其原先统一按 16 字节处理控制帧的判断。
有效 BAR/BA 继续交给原处理函数，ACK/CTS 的短帧路径保留。

## 验证范围

```sh
python3 tests/test-mtwifi-runtime-compat.py /path/to/mt79xx_20250408-705eb4.tar.xz /path/to/linux-6.18.71
python3 tests/test-mtwifi-frame-bounds.py /path/to/mt79xx_20250408-705eb4.tar.xz
python3 tests/test-mtwifi-npu-bridge.py /path/to/mt79xx_20250408-705eb4.tar.xz
```

测试零 fuzz 应用完整补丁链，分别编译原始/修复后的真实驱动地址函数和结构定义，
并运行 Linux 的 `dev_addr_check()`、`dev_addr_mod()`、`eth_hw_addr_set()`、
`fortify_memcpy_chk()`。原始版本复现两类告警；修复后检查内核地址同步、注册返回值、
线格式布局、16/24 字节 MIC 尾部复制、边界哨兵，并验证实际 FORTIFY 整体对象
越界检查仍能拦截越界。测试使用 ASan/UBSan，不执行任何密码学运算或硬件操作。

临时缓冲区测试运行真实分配/复制前导代码，使用分配器及复制器桩检测旧代码在
513/1500 字节帧上的容量不匹配，覆盖新代码的准确容量、非法长度、空指针和
分配失败。控制帧测试运行实际接收函数，覆盖短帧的每个前缀及最短有效 BAR/BA，
并检查只释放一次；覆盖的是内存和帧长度语义。

r10 尚需通过完整 OpenWrt 构建并刷机复查。独立 ARM64 模块编译检查缺少目标
`Module.symvers`，不能直接拿生成的 `.ko` 替换路由器上的 r9。
