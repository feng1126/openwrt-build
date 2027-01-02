/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_FW_ABI_H
#define HG_NPU_FW_ABI_H
/* Shared by RV32 firmware and the host. All words are 32-bit little endian. */
#define HG_FW_MAGIC 0x48474e50U
#define HG_FW_ABI 1U
#define HG_FW_VERSION 0x48470101U /* GET10 identifies this private HG ABI. */
#define HG_FW_SET 34U
#define HG_FW_GET 11U
#define HG_FW_SET_TX 35U
#define HG_FW_CAP_PPE 64U
#define HG_FW_CAP_PPE_READY 128U
#define HG_FW_CAP_RX 1U
#define HG_FW_CAP_WORKER_STOP 2U
#define HG_FW_CAP_TX 4U
#define HG_FW_CAP_TX_READY 8U
#define HG_FW_CAP_PAGE_POOL 16U
#define HG_FW_CAP_BOOT_READY 32U
#define HG_FW_RX_PAGES 5600U
#define HG_FW_RX_PAGE_BYTES 4096U
#define HG_FW_WORKERS 0x0eU
#define HG_FW_INFO_WORDS 8U
#define HG_FW_MODEL_MT7916 3U

struct hg_npu_fw_status {
	unsigned int magic, abi, capabilities, epoch;
	unsigned int running, stopped_mask, retired, model;
};

#define HG_FW_TX_CONFIG_WORDS 13U
#define HG_FW_TX_LAYOUT_PARSE 0U
#define HG_FW_TX_LAYOUT_COPY 1U
struct hg_npu_fw_tx_config {
	unsigned int magic, abi, epoch;
	unsigned int radio_regs, descriptors, txwi, count;
	unsigned int stride, parse_offset, parse_length, layout;
	unsigned int token_first, token_count;
};
#endif
