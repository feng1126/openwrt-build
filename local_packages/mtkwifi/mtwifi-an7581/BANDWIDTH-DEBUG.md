# HG5585 / X200 Pro 关联带宽诊断

基于 `hg5585f-cu-mtwifi-trial` 的 `63badbc` 增加补丁 008，不包含 rebase 分支的管理帧接收修复。日志提交将包 release 从 1 升至 2；后续 MAP R2/WAPP 依赖修复升至 3，见 [MAP-R2-BUILD.md](MAP-R2-BUILD.md)。原补丁 006 同步修正上下文，保留原有行为。

只增加日志，不改变能力位、带宽计算或关联结果。新手机侧日志只匹配当前 X200 Pro 地址 `6a:80:c8:4d:6e:0b`；手机随机 MAC 改变时需要同步修改补丁中的 `target`。

## 使用

需要重新编译并安装包含新模块的固件；修改源码不会让正在运行的旧模块出现这些日志。

1. 确认信道 11、HE40、向下扩展，按本次对照设置使用 `noscan=1`。
2. 在设备执行 `logread -f | grep HG_BW`，然后让手机关闭/打开 Wi-Fi 重连。
3. 保存一次连接的所有阶段，核对 peer MAC、AP MAC、频道和时间。可用 `dmesg | grep HG_BW` 回读仍在内核环形缓冲区中的日志。

| stage | 内容 |
|---|---|
| `ap-he-build` | AP 构造 HE 能力时的频道、配置/运行带宽、扩展方向、HE 宽度位及编码后的前四字节；这是驱动生成内容，不是空口发送成功的证明 |
| `assoc-wire` | 驱动收到的原始关联/重关联请求的手机和 AP 地址 |
| `assoc-ht-wire` | 原始 HT 能力字节、40MHz 支持位、40MHz 不容忍位 |
| `assoc-he-wire` | 原始六字节 HE MAC 能力、十一字节 HE PHY 能力及 2.4GHz 40MHz 位 |
| `peer-ht-parsed` | 驱动解析后的 HT 位、AP 当前 HT 带宽与 HT 计算结果 |
| `peer-he-parsed` | 已解析的 HE PHY 内容与 `he_ch_width`，不应将其当作原始空口字节 |
| `he-before-clamp` | 手机 HE 带宽位、手机上限、AP HT/HE 当前带宽，以及取较小值之前的状态 |
| `he-final` | 最终 RF 带宽及 `MaxHTPhyMode.BW` |

带宽字段多为驱动枚举而非 MHz：RF `0=20MHz`、`1=40MHz`。应同时查看原始 `width40_2g` 与 AP 运行值，不能只凭 `MaxCap` 反推手机声明。

判断：原始 HE 40MHz 位为 1、解析值为 0，检查解析/字段覆盖；解析值为 1、AP HE 为 20MHz，检查 AP 带宽更新；两侧都支持 40MHz而最终为 20MHz，检查带宽换算；原始位为 0，结合 AP 广播与其他 AP 对照判断手机策略。

原始请求每五秒最多记录两组，解析和带宽阶段各最多四条，AP 能力生成每五秒最多一条。没有抓到某个阶段时，间隔至少五秒重试。日志不打印 SSID、密码或安全信息元素。旧版本已有的管理帧不匹配日志不在本次修改范围内。

包含补丁 018 的驱动默认关闭频繁的 `ap-he-build` 日志，手机关联阶段日志
仍有独立控制；包含补丁 020 后，关联阶段 `HG_BW` 也默认关闭。需要诊断关联
带宽时，先执行 `echo 1 > /sys/module/mt_wifi/parameters/hg_bw_debug`，完成后
写回 0。需要核对 AP 构造能力时，临时执行
`echo 1 > /sys/module/mt_wifi/parameters/hg_bw_beacon_debug`，完成后写回 0。
开启后仍按每五秒最多一条限速；旧驱动没有这个参数，需要先更新驱动。

## 本地验证

```sh
python3 tests/test-mtwifi-bw-diagnostics.py /path/to/mt79xx_20250408-705eb4.tar.xz
```

检查固定源码 SHA256、完整补丁链零 fuzz 应用，并编译执行实际 IE 日志函数，覆盖目标 MAC 过滤、限频入口、HT/HE 能力位、重关联固定字段及截断/损坏 IE。使用 AddressSanitizer 和 UndefinedBehaviorSanitizer。该检查不代替完整内核模块编译和刷机验证。
