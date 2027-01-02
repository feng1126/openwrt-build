/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_BACKEND_H
#define HG_NPU_BACKEND_H

#include "hg_npu_rx.h"
#include "hg_npu_tx.h"

struct regmap;
struct hg_npu_backend;

struct hg_npu_backend_callbacks {
	/* Takes skb ownership; context/adapter must outlive pause and free. */
	void (*receive)(void *priv, struct sk_buff *skb, u32 info, u32 data);
};

struct hg_npu_backend_state {
	bool armed, running, paused, quiesced;
	int io_error;
	struct hg_npu_rx_stats rx;
	struct hg_npu_tx_stats tx;
};

/* Scheduler for the legacy MT7916 host-adapter register layout. No firmware
 * initialization, WFDMA takeover, TXWI/token translation or PPE registration.
 * Caller holds an airoha_npu_get() reference through free, supplies npu->dev,
 * the non-sleeping MMIO npu->regmap and npu->irqs[band]. It must first establish
 * exclusive ownership and compatibility of that firmware/band/register ABI.
 * alloc itself does not access MMIO or request IRQ; legacy sizes: RX512/TX1024.
 */
struct hg_npu_backend *hg_npu_backend_alloc(struct device *dma_dev,
	struct regmap *registers, int irq, u32 band,
	const struct hg_npu_backend_callbacks *callbacks, void *priv);
/* Provider-aware allocation, following mt76's NPU/PPE acquire/unwind order.
 * Only the MT7916 primary PCI HIF (14c3:7906) is accepted. Holds both provider
 * references through free. Still NO firmware probe/handshake or DMA activation;
 * caller must validate the firmware/profile before arm, as with raw alloc.
 */
struct hg_npu_backend *hg_npu_backend_attach(struct device *wlan_dev, u32 band,
	const struct hg_npu_backend_callbacks *callbacks, void *priv);
void hg_npu_backend_get_layout(struct hg_npu_backend *backend,
	struct hg_npu_rx_layout *rx, struct hg_npu_tx_layout *tx);
/* Process context; caller serializes all lifecycle methods. arm masks the
 * owned RX IRQ, requests it and pins live queues before hardware publication.
 * No firmware/queue may see the layout until arm succeeds. The caller then
 * initializes hardware with that layout before calling run. An error after
 * publication requires verified hardware stop, not immediate free.
 */
int hg_npu_backend_arm(struct hg_npu_backend *backend);
int hg_npu_backend_run(struct hg_npu_backend *backend);
/* Atomically gates submit, cancels completion work, synchronizes IRQ/NAPI.
 * Does NOT stop DMA, revoke PPE flows, release queues, or unpin this module.
 * Even on an MMIO error it completes host synchronization and retains memory.
 */
int hg_npu_backend_pause(struct hg_npu_backend *backend);
/* Only AFTER pause and externally proven hardware DMA/host reads have stopped.
 * No supported firmware stop protocol is implemented here. */
int hg_npu_backend_mark_quiesced(struct hg_npu_backend *backend);
int hg_npu_backend_submit(struct hg_npu_backend *backend, struct sk_buff *skb,
	const void *metadata, u32 metadata_len);
/* Vendor TX-free event path, after validating adapter/token/epoch. Separate
 * from host descriptor polling. Must be synchronized before quiesced/free. */
int hg_npu_backend_tx_done(struct hg_npu_backend *backend, u32 token);
bool hg_npu_backend_token_pending(struct hg_npu_backend *backend, u32 token);
/* Atomic-context MMIO query: 1 when the firmware consumed every published
 * host descriptor, 0 when pending, negative on MMIO/protocol/shutdown error.
 * Not a TX-free/payload-read completion; peer fences additionally drain the
 * radio TX DMA descriptor consumer before changing WCID/key state.
 */
int hg_npu_backend_host_tx_empty(struct hg_npu_backend *backend);
/* Route owners must unpublish/synchronize their vendor RCU slot and release
 * these pins before backend_free. Caller serializes against lifecycle/free.
 */
int hg_npu_backend_pin_route(struct hg_npu_backend *backend);
void hg_npu_backend_unpin_route(struct hg_npu_backend *backend);
void hg_npu_backend_get_state(struct hg_npu_backend *backend,
	struct hg_npu_backend_state *state);
/* Refuses an armed backend until paused AND hardware marked quiesced. */
int hg_npu_backend_free(struct hg_npu_backend *backend);

#endif
