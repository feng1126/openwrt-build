# HG 本地增量构建与残留清理

在定制仓库运行 `bash ./build.sh`。默认使用仓库下的 `openwrt/`，也可通过
`OPENWRT_DIR=/path/to/openwrt bash ./build.sh` 指定已有源码树。脚本不会自动
拉取定制仓库；需要最新修复时先更新当前分支。

默认保留工具链、下载目录、ccache 和可复用构建结果。`HG_CLEAN=1` 才会清理
构建输出；进程残留清理不会删除这些缓存。

每次启动先检查该源码树的 `.hg-build-cache/build.lock`：

- 没有占用时直接编译，锁文件留在磁盘不影响复用。
- **每次启动默认结束同一源码树上一轮已确认的构建，即使它仍在运行**，以及
  仍持有同一 flock 的子进程。先发 TERM，三秒后仍未退出才发 KILL，随后重新
  获取锁；仍无法取得锁时退出，不继续写构建目录。
- 旧脚本没有完整进程记录时，核对进程实际打开的 build.sh、路径、持锁关系，
  或确认其为 init/已知 subreaper 接管的构建残留。支持旧 bash 启动后切换 cwd
  的情况。无法确认归属的占用继续保留，需人工核对，不仅按 make/bash 名称杀进程。

构建结束、失败、Ctrl+C 或 TERM 退出时，同样回收仍持锁的本轮子进程，随后释放
构建锁。下载、feeds 和 make 使用可被信号中断的等待方式。SIGKILL 或宿主机崩溃
无法运行退出清理，下次启动会再次检查残留。`tee` 不继承构建锁。

自动清理使用 Linux `/proc/*/fdinfo` 验证实际锁关系、PID 启动时间/boot ID/PID
命名空间验证控制进程身份。优先用 Python pidfd 接口；旧 Python 在已知 Linux
ABI 上直接调用 pidfd 系统调用。内核/容器不支持 pidfd 时，兼容路径会在每次
发送信号前重新核对 PID 启动时间、用户、工作目录和 flock，再核对一次身份。
该路径不能提供 pidfd 的原子身份保证，会明确打印兼容提示。无法确认进程归属
时停止处理，不强行解锁；其他构建目录及仅打开锁文件的无关进程会保留。
不要删除正在使用的锁文件。

相关测试只使用临时 Git 仓库和受控子进程，不编译固件：

```sh
python3 tests/test-hg-build-lock.py
python3 tests/test-hg-build-processes.py
HG_TEST_PIDFD_MODE=no-python python3 tests/test-hg-build-processes.py
HG_TEST_PIDFD_MODE=no-kernel python3 tests/test-hg-build-processes.py
python3 tests/test-hg-build-signals.py
python3 tests/test-hg-build-cache.py
```
