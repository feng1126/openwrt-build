# HG 本地增量构建与残留清理

在定制仓库运行 `bash ./build.sh`。默认使用仓库下的 `openwrt/`，也可通过
`OPENWRT_DIR=/path/to/openwrt bash ./build.sh` 指定已有源码树。脚本不会自动
拉取定制仓库；需要最新修复时先更新当前分支。

默认保留工具链、下载目录、ccache 和可复用构建结果。`HG_CLEAN=1` 才会清理
构建输出；进程残留清理不会删除这些缓存。

每次启动先检查该源码树的 `.hg-build-cache/build.lock`：

- 没有占用时直接编译，锁文件留在磁盘不影响复用。
- 已记录的上次构建控制进程仍在运行时，保留它并打印占用信息，避免并发构建。
- 上次控制进程已退出时，检查仍持有同一 flock 的进程及其工作目录，自动清理
  确认属于此轮构建的残留。先发 TERM，三秒后仍未退出才发 KILL，随后重新
  获取锁；仍无法取得锁时退出，不继续写构建目录。
- 旧脚本没有完整进程记录时，只清理能确认是已被 init/已知 subreaper 接管的
  残留；无法确认归属的占用继续保留，需人工核对。不会仅按 make/bash 名称杀进程。

构建结束、失败、Ctrl+C 或 TERM 退出时，同样回收仍持锁的本轮子进程，随后释放
构建锁。下载、feeds 和 make 使用可被信号中断的等待方式。SIGKILL 或宿主机崩溃
无法运行退出清理，下次启动会再次检查残留。`tee` 不继承构建锁。

自动清理使用 Linux `/proc/*/fdinfo` 验证实际锁关系、PID 启动时间/boot ID/PID
命名空间验证控制进程身份，使用 pidfd 发送信号，避免误伤复用相同 PID 的进程。
无法读取进程信息或缺少 pidfd 支持时，不强行解锁。不要删除正在使用的锁文件。

相关测试只使用临时 Git 仓库和受控子进程，不编译固件：

```sh
python3 tests/test-hg-build-lock.py
python3 tests/test-hg-build-processes.py
python3 tests/test-hg-build-cache.py
```
