// SPDX-License-Identifier: GPL-2.0-only
#include <linux/delay.h>
#include <linux/errno.h>
#include <linux/module.h>
#include <linux/string.h>
#include "hg_npu_fw.h"

static_assert(sizeof(struct hg_npu_fw_status) == HG_FW_INFO_WORDS * 4);
static_assert(sizeof(struct hg_npu_fw_tx_config) == HG_FW_TX_CONFIG_WORDS * 4);

int hg_npu_fw_query(struct airoha_npu *npu, struct hg_npu_fw_status *status)
{
	u32 required = HG_FW_CAP_RX | HG_FW_CAP_WORKER_STOP | HG_FW_CAP_PAGE_POOL;
	u32 version = 0;
	int ret;

#if IS_REACHABLE(CONFIG_NET_AIROHA_NPU)
	if (!npu || !status || !npu->ops.wlan_get_msg || !npu->ops.wlan_send_msg)
		return -EOPNOTSUPP;
	memset(status, 0, sizeof(*status));
	/* Query the established version opcode before sending our extension.
	 * Old generic/vendor firmware must never interpret GET11 as HG state. */
	ret = airoha_npu_wlan_get_msg(npu, 0,
		WLAN_FUNC_GET_WAIT_NPU_VERSION, &version, sizeof(version), GFP_KERNEL);
	if (ret)
		return ret;
	if (version != HG_FW_VERSION)
		return -EOPNOTSUPP;
	ret = airoha_npu_wlan_get_msg(npu, 0,
		(enum airoha_npu_wlan_get_cmd)HG_FW_GET,
		status, sizeof(*status), GFP_KERNEL);
	if (ret)
		return ret;
	if (status->magic != HG_FW_MAGIC || status->abi != HG_FW_ABI ||
	    status->model != HG_FW_MODEL_MT7916 ||
	    (status->capabilities & required) != required)
		return -EOPNOTSUPP;
	if (!(status->capabilities & HG_FW_CAP_BOOT_READY))
		return -EAGAIN;
	if (status->running > 1 || status->retired > 1 ||
	    (status->stopped_mask & ~HG_FW_WORKERS))
		return -EPROTO;
	return 0;
#else
	(void)npu;
	(void)status;
	(void)required;
	(void)version;
	(void)ret;
	return -EOPNOTSUPP;
#endif
}
EXPORT_SYMBOL_GPL(hg_npu_fw_query);

int hg_npu_fw_configure(struct hg_npu_fw *fw, struct airoha_npu *npu, u32 epoch)
{
	struct hg_npu_fw_status status;
	u32 payload[] = { HG_FW_MAGIC, HG_FW_ABI, epoch };
	int ret;

	if (!fw || !epoch)
		return -EINVAL;
	if (fw->npu)
		return -EALREADY;
	ret = hg_npu_fw_query(npu, &status);
	if (ret)
		return ret;
	if (status.running || (status.epoch && status.stopped_mask != HG_FW_WORKERS))
		return -EBUSY;
	if (epoch <= status.epoch)
		return -ESTALE;
	ret = airoha_npu_wlan_send_msg(npu, 0,
		(enum airoha_npu_wlan_set_cmd)HG_FW_SET,
		payload, sizeof(payload), GFP_KERNEL);
	if (ret)
		return ret;
	ret = hg_npu_fw_query(npu, &status);
	if (ret)
		return ret;
	if (status.epoch != epoch || status.running || status.retired)
		return -EPROTO;
	fw->npu = npu;
	fw->epoch = epoch;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_fw_configure);

int hg_npu_fw_configure_tx(struct hg_npu_fw *fw, u32 band,
	const struct hg_npu_fw_tx_config *config)
{
	struct hg_npu_fw_status status;
	struct hg_npu_fw_tx_config payload;
	int ret;

	if (!fw || !fw->npu || !config || band > 1)
		return -EINVAL;
	ret = hg_npu_fw_query(fw->npu, &status);
	if (ret)
		return ret;
	if (!(status.capabilities & HG_FW_CAP_TX))
		return -EOPNOTSUPP;
	if (status.epoch != fw->epoch || status.retired)
		return -ESTALE;
	if (status.running || status.stopped_mask != HG_FW_WORKERS)
		return -EBUSY;
	payload = *config;
	payload.magic = HG_FW_MAGIC;
	payload.abi = HG_FW_ABI;
	payload.epoch = fw->epoch;
	return airoha_npu_wlan_send_msg(fw->npu, band,
		(enum airoha_npu_wlan_set_cmd)HG_FW_SET_TX,
		&payload, sizeof(payload), GFP_KERNEL);
}
EXPORT_SYMBOL_GPL(hg_npu_fw_configure_tx);

int hg_npu_fw_start(struct hg_npu_fw *fw)
{
	struct hg_npu_fw_status status;
	u32 value = 1;
	int ret;

	if (!fw || !fw->npu)
		return -EINVAL;
	ret = hg_npu_fw_query(fw->npu, &status);
	if (ret)
		return ret;
	if (status.epoch != fw->epoch || status.retired)
		return -ESTALE;
	if (status.running)
		return -EALREADY;
	ret = airoha_npu_wlan_send_msg(fw->npu, 0,
		WLAN_FUNC_SET_WAIT_NPU_INIT_DONE, &value, sizeof(value), GFP_KERNEL);
	if (ret)
		return ret;
	ret = hg_npu_fw_query(fw->npu, &status);
	if (ret)
		return ret;
	return status.epoch == fw->epoch && status.running && !status.retired ? 0 : -EPROTO;
}
EXPORT_SYMBOL_GPL(hg_npu_fw_start);

int hg_npu_fw_stop_workers(struct hg_npu_fw *fw)
{
	struct hg_npu_fw_status status;
	u32 value = 0;
	int ret, i;

	if (!fw || !fw->npu)
		return -EINVAL;
	ret = hg_npu_fw_query(fw->npu, &status);
	if (ret)
		return ret;
	if (status.epoch != fw->epoch)
		return -ESTALE;
	ret = airoha_npu_wlan_send_msg(fw->npu, 0,
		WLAN_FUNC_SET_WAIT_NPU_INIT_DONE, &value, sizeof(value), GFP_KERNEL);
	if (ret)
		return ret;
	for (i = 0; i < 20; i++) {
		ret = hg_npu_fw_query(fw->npu, &status);
		if (ret)
			return ret;
		if (status.epoch != fw->epoch)
			return -ESTALE;
		if (!status.running && status.retired && status.stopped_mask == HG_FW_WORKERS)
			return 0;
		usleep_range(1000, 1500);
	}
	return -ETIMEDOUT;
}
EXPORT_SYMBOL_GPL(hg_npu_fw_stop_workers);
