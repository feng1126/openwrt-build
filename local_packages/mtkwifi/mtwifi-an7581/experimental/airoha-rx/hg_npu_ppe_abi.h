/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_PPE_ABI_H
#define HG_NPU_PPE_ABI_H
/* Private matched firmware ABI. No CPU pointer is exposed in these records. */
#define HG_PPE_MAGIC 0x48505045U
#define HG_PPE_SET 36U
#define HG_PPE_RUN_SET 37U
#define HG_PPE_GET 12U
#define HG_FW_CAP_PPE 64U
#define HG_FW_CAP_PPE_READY 128U
#define HG_PPE_INGRESS_COUNT 256U
#define HG_PPE_COMPLETION_COUNT 1024U
#define HG_PPE_BUFFER_COUNT 768U
#define HG_PPE_BUFFER_BYTES 2048U
#define HG_PPE_TDMA_COUNT 128U
#define HG_PPE_STATION_COUNT 1024U
#define HG_PPE_STATION_AUTHORIZED 1U
#define HG_PPE_RX_ETHERNET 3U
#define HG_PPE_TX_SLOW 2U
#define HG_PPE_DATA_BAND(d) (((d) >> 9) & 1U)
#define HG_PPE_DATA_BSS(d) (((d) >> 2) & 127U)
#define HG_PPE_DATA(kind, band, bss, wcid, priority) ((kind) | (((bss) & 127U) << 2) | \
	(((band) & 1U) << 9) | (((priority) & 7U) << 10) | ((wcid) << 16))
#define HG_PPE_HOST_TOKEN_FIRST(b) ((b) ? 6144U : 2048U)
#define HG_PPE_TOKEN_FIRST(b) ((b) ? 7168U : 3072U)
#define HG_PPE_TOKEN_COUNT 1024U
#define HG_PPE_CONFIG_WORDS 19U

struct hg_npu_ppe_config {
	unsigned int magic, abi, epoch;
	unsigned int control, ingress, ingress_count, capacity;
	unsigned int buffers, buffer_count, stations, station_count;
	unsigned int completions, completion_count, tdma_count;
	unsigned int token_first0, token_first1, token_count;
	unsigned int reserved[2];
};

/* Fields have one writer. ARM writes epoch, ingress_producer, done_producer
 * and fence_request; RV32 writes the consumers, fence_ack and status fields.
 * Publishing either producer/consumer requires a full device/coherent fence. */
struct hg_npu_ppe_control {
	unsigned int epoch, run, ingress_producer, ingress_consumer;
	unsigned int done_producer, done_consumer, fence_request, fence_ack;
	unsigned int flags, fault, rx_live, tx_live;
	unsigned int rx_count, tx_count, rx_return, tx_slow;
	unsigned int tdma_flags, stats_sequence;
	unsigned int rx_packets_low[2], rx_packets_high[2];
	unsigned int rx_bytes_low[2], rx_bytes_high[2];
	unsigned int tx_packets_low[2], tx_packets_high[2];
	unsigned int tx_bytes_low[2], tx_bytes_high[2];
	unsigned int reserved[30];
};

struct hg_npu_ppe_ingress {
	unsigned int ctrl, address, metadata, priority;
};

struct hg_npu_ppe_completion {
	unsigned int token, epoch;
};

/* A nonzero even sequence publishes a complete immutable snapshot. ARM
 * invalidates it before a peer/key transition. RV32 rechecks the sequence
 * after copying and the peer fence acknowledges its task boundary. */
struct hg_npu_ppe_station {
	unsigned int sequence, generation, flags, wcid, band, bss;
	unsigned char address[6], padding[2];
	unsigned char metadata[76];
	unsigned int overhead, reserved[4];
};

#define HG_PPE_INFO_WORDS 8U
struct hg_npu_ppe_status {
	unsigned int magic, epoch, ready, rx_live;
	unsigned int tx_live, fault, tdma_flags, fence_ack;
};
#endif
