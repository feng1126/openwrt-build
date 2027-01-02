/* SPDX-License-Identifier: GPL-2.0-only */
/* Matched HG MT7916 lifecycle; legacy WHNAT hooks are intentionally unused. */
#include "rt_config.h"
#include "hg_npu_vendor.h"
#include "hg_airoha/hg_npu_route.h"
#include "hg_airoha/hg_npu_wfdma.h"
#include "hg_airoha/hg_npu_ppe.h"
#include <net/pkt_cls.h>
#include "hg_airoha_rx_bridge.h"
#include "chip/mt7916_cr.h"
#include <linux/delay.h>
#include <linux/iommu.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pci.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/workqueue.h>

#ifdef HG_AIROHA_NPU_BACKEND
static bool hg_npu_enable = true;
module_param_named(hg_npu_enable, hg_npu_enable, bool, 0444);
MODULE_PARM_DESC(hg_npu_enable, "Enable only the matched HG firmware transport at cold initialization");
static bool hg_npu_poisoned;
module_param_named(hg_npu_poisoned, hg_npu_poisoned, bool, 0444);

struct hg_pool_page { void *cpu; dma_addr_t dma; };
struct hg_npu_port {
	RTMP_ADAPTER *ad;
	struct airoha_npu *npu;
	struct hg_npu_fw fw;
	struct hg_npu_backend *backend[2];
	struct hg_npu_route *route;
	struct hg_npu_ppe *ppe;
	struct airoha_ppe_dev *ppe_dev;
	bool ppe_published, ppe_active, stats_folded;
	struct hg_mtwifi_rx_context receive[2];
	struct pci_hif_chip *chip[2];
	struct hif_pci_rx_ring *rx[2];
	struct hif_pci_tx_ring *tx[2];
	struct pci_dev *pci[2];
	struct hg_npu_wfdma dma[2];
	struct hg_pool_page *pages;
	__le32 *page_table;
	dma_addr_t page_table_dma;
	void *tx_desc[2], *txwi[2];
	dma_addr_t tx_desc_dma[2], txwi_dma[2];
	u32 stride, parse_offset, parse_length, tx_layout;
	u32 irq_enable[2], irq_disable[2];
	u32 saved_tx_base[2], saved_tx_count[2], saved_tx_cpu[2];
	u32 tx_res[2], rx_res[2], slow_res, port_type;
	u8 saved_swq[DBDC_BAND_NUM][PACKET_TYPE_NUM][WMM_QUE_NUM];
	u32 peer_fences, ppe_fence;
	spinlock_t peer_lock;
	struct mutex life_lock;
	struct delayed_work health;
	bool armed[2], published, active, closing, quiet, poisoned, module_pin;
	const char *stage;
};

static void hg_ppe_fold_stats(struct hg_npu_port *p);
static int hg_ppe_stop(struct hg_npu_port *p);
static int hg_ppe_start(struct hg_npu_port *p);
static void hg_ppe_cache(struct hg_npu_port *p, TX_BLK *b);

static struct hg_npu_port *hg_port(RTMP_ADAPTER *ad)
{
	return ad ? READ_ONCE(ad->hg_npu_port) : NULL;
}

static void hg_reason(RTMP_ADAPTER *ad, const char *reason)
{
	strscpy(ad->hg_npu_reason, reason, sizeof(ad->hg_npu_reason));
}

static bool hg_dma_address_ok(dma_addr_t address, size_t length)
{
	return address >= 0x80000000ULL && address < 0xc0000000ULL &&
		length <= 0xc0000000ULL - address;
}

static int hg_send(struct hg_npu_port *p, u32 band,
	enum airoha_npu_wlan_set_cmd command, u32 value)
{
	return airoha_npu_wlan_send_msg(p->npu, band, command,
		&value, sizeof(value), GFP_KERNEL);
}

static void hg_poison(struct hg_npu_port *p, const char *reason)
{
	u32 i;

	WRITE_ONCE(p->poisoned, true);
	WRITE_ONCE(p->active, false);
	WRITE_ONCE(hg_npu_poisoned, true);
	hg_reason(p->ad, reason);
	if (p->ppe) hg_npu_ppe_gate_ingress(p->ppe, false);
	if (p->route)
		hg_npu_route_deactivate(p->route);
	/* Prevent subsequent radio DMA even if the vendor SER path tries to
	 * re-enable WFDMA. Published allocations remain pinned until reboot. */
	for (i = 0; i < 2; i++)
		if (p->pci[i])
			pci_clear_master(p->pci[i]);
	RTMP_SET_FLAG(p->ad, fRTMP_ADAPTER_NIC_NOT_EXIST);
	pr_err_ratelimited("HG_NPU transport quarantined: %s; reboot required\n", reason);
}

int hg_mtwifi_npu_preflight(void *adapter)
{
	(void)adapter;
	return READ_ONCE(hg_npu_poisoned) ? -EIO : 0;
}

static int hg_find_rings(struct hg_npu_port *p)
{
	struct _PCI_HIF_T *hif = hc_get_hif_ctrl(p->ad->hdev_ctrl);
	RTMP_CHIP_CAP *cap = hc_get_chip_cap(p->ad->hdev_ctrl);
	u32 i, j, band;
	struct pci_hif_chip *chip;
	resource_size_t primary, auxiliary;

	if (!IS_MT7916(p->ad) || !hif || !hif->main_hif_chip || !hif->slave_hif_chip)
		return -EOPNOTSUPP;
	p->chip[0] = hif->main_hif_chip;
	p->chip[1] = hif->slave_hif_chip;
	for (i = 0; i < 2; i++) {
		struct device *dev = p->chip[i]->pdev;

		if (!dev || !dev_is_pci(dev) || device_iommu_mapped(dev))
			return -EOPNOTSUPP;
		p->pci[i] = to_pci_dev(dev);
		if (p->pci[i]->vendor != 0x14c3 ||
		    p->pci[i]->device != (i ? 0x790a : 0x7906))
			return -EOPNOTSUPP;
	}
	primary = pci_resource_start(p->pci[0], 0);
	auxiliary = pci_resource_start(p->pci[1], 0);
	if (primary >= 0x24000000 && primary < 0x28000000 &&
	    auxiliary >= 0x20000000 && auxiliary < 0x24000000)
		p->port_type = 2; /* 2G on SoC PCIe1, 5G on SoC PCIe0. */
	else if (primary >= 0x20000000 && primary < 0x24000000 &&
		 auxiliary >= 0x24000000 && auxiliary < 0x28000000)
		p->port_type = 3;
	else
		return -EOPNOTSUPP;
	p->slow_res = ~0U;
	for (i = 0; i < hif->rx_res_num; i++) {
		struct hif_pci_rx_ring *r = pci_get_rx_ring_by_ridx(hif, i);

		if (r->ring_attr != HIF_RX_DATA)
			continue;
		if (r->band_idx == BAND0_RX_PCIE0) band = 0;
		else if (r->band_idx == BAND1_RX_PCIE1) band = 1;
		else continue;
		if (p->rx[band] || r->ring_size != 1536)
			return -EOPNOTSUPP;
		p->rx[band] = r;
		p->rx_res[band] = i;
	}
	for (i = 0; i < hif->tx_res_num; i++) {
		struct hif_pci_tx_ring *r = pci_get_tx_ring_by_ridx(hif, i);

		if (r->ring_attr != HIF_TX_DATA)
			continue;
		if (r->band_idx == BAND0) band = 0;
		else if (r->band_idx == BAND1_TX_PCIE1) band = 1;
		else if (r->band_idx == BAND1) { p->slow_res = i; continue; }
		else continue;
		if (p->tx[band] || r->ring_size < 8 || r->ring_size > 2048)
			return -EOPNOTSUPP;
		p->tx[band] = r;
		p->tx_res[band] = i;
	}
	if (!p->rx[0] || !p->rx[1] || !p->tx[0] || !p->tx[1] || p->slow_res == ~0U)
		return -EOPNOTSUPP;
	/* Confirm that each selected ring really belongs to the chosen HIF. */
	for (i = 0; i < 2; i++) {
		bool found_rx = false, found_tx = false;

		chip = p->chip[i];
		for (j = 0; j < chip->rx_res_num; j++) if (&chip->RxRing[j] == p->rx[i]) found_rx = true;
		for (j = 0; j < chip->tx_res_num; j++) if (&chip->TxRing[j] == p->tx[i]) found_tx = true;
		if (!found_rx || !found_tx || !chip->CSRBaseAddress ||
		    pci_resource_len(p->pci[i], 0) > ~0U)
			return -EOPNOTSUPP;
		p->dma[i].bar = chip->CSRBaseAddress;
		p->dma[i].bar_size = pci_resource_len(p->pci[i], 0);
		p->dma[i].rx_ring = p->rx[i]->hw_desc_base;
		p->dma[i].irq_mask = chip->int_ena_reg_addr;
		p->dma[i].rx_irq_bit = p->rx[i]->hw_int_mask;
		p->dma[i].glo_cfg = i ?
			WF_WFDMA_HOST_DMA0_PCI1_BASE(WF_WFDMA_HOST_DMA0_PCIE1_WPDMA_GLO_CFG_ADDR) :
			WF_WFDMA_HOST_DMA0_PCI_BASE(WF_WFDMA_HOST_DMA0_WPDMA_GLO_CFG_ADDR);
	}
	p->parse_length = cap->CtParseLen;
	if (!p->parse_length || p->parse_length > 128 || cap->tx_hw_hdr_len != 32)
		return -EOPNOTSUPP;
#ifdef CTXD_MEM_CPY
	p->tx_layout = HG_FW_TX_LAYOUT_COPY;
	p->stride = p->chip[0]->ctxd_size_unit;
	p->parse_offset = p->chip[0]->ct_partial_payload_offset;
	if (p->stride < 76 || p->stride > 512 || (p->stride & 3) ||
	    p->parse_offset < 76 || p->parse_offset > p->stride ||
	    p->parse_length > p->stride - p->parse_offset)
		return -EOPNOTSUPP;
#else
	p->tx_layout = HG_FW_TX_LAYOUT_PARSE;
	p->stride = 256;
#endif
	return 0;
}

static int hg_alloc_pools(struct hg_npu_port *p)
{
	u32 i;
	struct device *dev = p->npu->dev;

	p->pages = kvcalloc(HG_FW_RX_PAGES, sizeof(*p->pages), GFP_KERNEL);
	if (!p->pages)
		return -ENOMEM;
	p->page_table = dma_alloc_coherent(dev, HG_FW_RX_PAGES * 4,
		&p->page_table_dma, GFP_KERNEL);
	if (!p->page_table)
		return -ENOMEM;
	if (!hg_dma_address_ok(p->page_table_dma, HG_FW_RX_PAGES * 4))
		return -ERANGE;
	for (i = 0; i < HG_FW_RX_PAGES; i++) {
		p->pages[i].cpu = dma_alloc_coherent(dev, HG_FW_RX_PAGE_BYTES,
			&p->pages[i].dma, GFP_KERNEL);
		if (!p->pages[i].cpu)
			return -ENOMEM;
		if (!hg_dma_address_ok(p->pages[i].dma, HG_FW_RX_PAGE_BYTES) ||
		    (p->pages[i].dma & (HG_FW_RX_PAGE_BYTES - 1)))
			return -ERANGE;
		memset(p->pages[i].cpu, 0, HG_FW_RX_PAGE_BYTES);
		p->page_table[i] = cpu_to_le32(lower_32_bits(p->pages[i].dma));
	}
	for (i = 0; i < 2; i++) {
		size_t desc_size = p->tx[i]->ring_size * 16;
		size_t wi_size = p->tx[i]->ring_size * p->stride;

		p->tx_desc[i] = dma_alloc_coherent(dev, desc_size, &p->tx_desc_dma[i], GFP_KERNEL);
		p->txwi[i] = dma_alloc_coherent(dev, wi_size, &p->txwi_dma[i], GFP_KERNEL);
		if (!p->tx_desc[i] || !p->txwi[i])
			return -ENOMEM;
		if (!hg_dma_address_ok(p->tx_desc_dma[i], desc_size) ||
		    !hg_dma_address_ok(p->txwi_dma[i], wi_size))
			return -ERANGE;
		memset(p->tx_desc[i], 0, desc_size);
		memset(p->txwi[i], 0, wi_size);
	}
	dma_wmb();
	return 0;
}

static void hg_free_pools(struct hg_npu_port *p)
{
	u32 i;
	struct device *dev = p->npu->dev;

	if (p->pages) {
		for (i = 0; i < HG_FW_RX_PAGES; i++)
			if (p->pages[i].cpu)
				dma_free_coherent(dev, HG_FW_RX_PAGE_BYTES, p->pages[i].cpu, p->pages[i].dma);
		kvfree(p->pages);
	}
	if (p->page_table)
		dma_free_coherent(dev, HG_FW_RX_PAGES * 4, p->page_table, p->page_table_dma);
	for (i = 0; i < 2; i++) {
		if (p->tx_desc[i]) dma_free_coherent(dev, p->tx[i]->ring_size * 16, p->tx_desc[i], p->tx_desc_dma[i]);
		if (p->txwi[i]) dma_free_coherent(dev, p->tx[i]->ring_size * p->stride, p->txwi[i], p->txwi_dma[i]);
	}
}

static void hg_health(struct work_struct *work);

int hg_mtwifi_npu_prepare(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p;
	struct hg_npu_fw_status status;
	struct hg_npu_backend_callbacks cb = { .receive = hg_mtwifi_npu_receive };
	u32 i;
	int ret;

	if (!hg_npu_enable) { hg_reason(ad, "module_disabled"); return 0; }
	if (READ_ONCE(hg_npu_poisoned) || hg_port(ad))
		return -EIO;
	p = kzalloc(sizeof(*p), GFP_KERNEL);
	if (!p) { hg_reason(ad, "allocation_failed"); return 0; }
	p->ad = ad;
	p->stage = "prepare";
	mutex_init(&p->life_lock);
	spin_lock_init(&p->peer_lock);
	INIT_DELAYED_WORK(&p->health, hg_health);
	ret = hg_find_rings(p);
	if (ret) goto fail_context;
	p->npu = airoha_npu_get(&p->pci[0]->dev);
	if (IS_ERR_OR_NULL(p->npu)) { ret = -EOPNOTSUPP; goto fail_context; }
	for (i = 0; i < 50; i++) {
		ret = hg_npu_fw_query(p->npu, &status);
		if (ret != -EAGAIN) break;
		msleep(20);
	}
	if (!ret && status.epoch == ~0U) ret = -ESTALE;
	if (ret) goto fail_npu;
	if (!(status.capabilities & HG_FW_CAP_PPE)) { ret = -EOPNOTSUPP; goto fail_npu; }
	ret = hg_npu_fw_configure(&p->fw, p->npu, status.epoch + 1);
	if (ret) goto fail_npu;
	for (i = 0; i < 50; i++) {
		ret = hg_npu_fw_query(p->npu, &status);
		if (ret) goto fail_npu;
		if (status.epoch != p->fw.epoch) { ret = -ESTALE; goto fail_npu; }
		if (status.stopped_mask == HG_FW_WORKERS) break;
		usleep_range(1000, 1500);
	}
	if (status.stopped_mask != HG_FW_WORKERS) { ret = -ETIMEDOUT; goto fail_npu; }
	for (i = 0; i < 2; i++) {
		p->receive[i].adapter = ad;
		p->receive[i].band = i;
		p->receive[i].reordered = false;
		p->backend[i] = hg_npu_backend_attach(&p->pci[0]->dev, i, &cb, &p->receive[i]);
		if (IS_ERR(p->backend[i])) { p->backend[i] = NULL; ret = -ENOMEM; goto fail_backends; }
	}
	p->ppe_dev = airoha_ppe_get_dev(&p->pci[0]->dev);
	if (IS_ERR_OR_NULL(p->ppe_dev)) { p->ppe_dev = NULL; ret = -EOPNOTSUPP; goto fail_backends; }
	ret = airoha_ppe_dev_wlan_tx_gate(p->ppe_dev, false);
	if (ret) goto fail_ppe_dev;
	p->ppe = hg_npu_ppe_alloc(p->npu->dev, p->fw.epoch);
	if (IS_ERR(p->ppe)) { ret = PTR_ERR(p->ppe); p->ppe = NULL; goto fail_ppe_dev; }
	ret = hg_alloc_pools(p);
	if (ret) goto fail_pools;
	p->route = hg_npu_route_alloc(p->backend[0], p->backend[1], 2048, 6144, 1024, p->fw.epoch);
	if (IS_ERR(p->route)) { p->route = NULL; ret = -ENOMEM; goto fail_pools; }
	ret = hg_mtwifi_npu_bind_tx_route(ad, p->route);
	if (ret) goto fail_route;
	WRITE_ONCE(ad->hg_npu_port, p);
	hg_reason(ad, "prepared_not_published");
	return 0;
fail_route:
	hg_npu_route_free(p->route);
fail_pools:
	hg_free_pools(p);
if (p->ppe) hg_npu_ppe_free(p->ppe);
fail_ppe_dev:
	if (p->ppe_dev) airoha_ppe_put_dev(p->ppe_dev);
fail_backends:
	for (i = 0; i < 2; i++) if (p->backend[i]) hg_npu_backend_free(p->backend[i]);
fail_npu:
	airoha_npu_put(p->npu);
fail_context:
	hg_reason(ad, ret == -EOPNOTSUPP ? "firmware_or_topology_mismatch" : "prepare_failed");
	pr_info("HG_NPU inactive before DMA publication: %d\n", ret);
	kfree(p);
	return 0; /* Ordinary PCI is intact before any address publication. */
}

static int hg_reg_write(struct hg_npu_port *p, u32 reg, u32 value)
{
	u32 check;
	int ret = regmap_write(p->npu->regmap, reg, value);
	if (!ret) ret = regmap_read(p->npu->regmap, reg, &check);
	return ret ? ret : check == value ? 0 : -EIO;
}

static int hg_radio_write(struct hg_npu_port *p, u32 band, u32 reg, u32 value)
{
	writel(value, p->dma[band].bar + reg);
	return readl(p->dma[band].bar + reg) == value ? 0 : -EIO;
}

static int hg_publish_host(struct hg_npu_port *p, u32 band)
{
	struct hg_npu_rx_layout rx;
	struct hg_npu_tx_layout tx;
	u32 i, r, values[4];
	int ret;

	hg_npu_backend_get_layout(p->backend[band], &rx, &tx);
	for (i = 0; i < 2; i++) {
		r = 0x30d000 + (i ? 0xa0 : 0x180) + band * 16;
		values[0] = lower_32_bits(i ? tx.descriptors : rx.descriptors);
		values[1] = i ? tx.count : rx.count;
		values[2] = values[3] = 0;
		if (!hg_dma_address_ok(i ? tx.descriptors : rx.descriptors,
			(i ? sizeof(struct hg_npu_tx_desc) : sizeof(struct hg_npu_rx_desc)) * values[1]))
			return -ERANGE;
		for (u32 j = 0; j < 4; j++) {
			ret = hg_reg_write(p, r + j * 4, values[j]);
			if (ret) return ret;
		}
	}
	return 0;
}

static int hg_configure_radio(struct hg_npu_port *p, u32 band)
{
	struct hg_npu_fw_tx_config cfg = {0};
	struct hg_npu_wfdma *w = &p->dma[band];
	u32 desc = 0, t = p->tx[band]->hw_desc_base, owned;
	int ret;

	p->irq_enable[band] = p->chip[band]->int_enable_mask;
	p->irq_disable[band] = p->chip[band]->intDisableMask;
	owned = p->rx[band]->hw_int_mask | p->tx[band]->hw_int_mask;
	p->chip[band]->int_enable_mask &= ~owned;
	p->chip[band]->intDisableMask |= owned;
	ret = hg_radio_write(p, band, w->irq_mask,
		p->chip[band]->int_enable_mask & ~p->chip[band]->intDisableMask);
	if (ret) return ret;
	ret = hg_send(p, band, WLAN_FUNC_SET_WAIT_PCIE_ADDR,
		pci_resource_start(p->pci[band], 0) + w->rx_ring);
	if (ret) return ret;
	ret = hg_send(p, band, WLAN_FUNC_SET_WAIT_DESC, 1536);
	if (ret) return ret;
	ret = airoha_npu_wlan_get_msg(p->npu, band,
		WLAN_FUNC_GET_WAIT_RXDESC_BASE, &desc, sizeof(desc), GFP_KERNEL);
	if (ret) return ret;
	if ((desc & 15) || desc < 0x1e800000U || desc > 0x1e878000U - 1536 * 16)
		return -ERANGE;
	ret = hg_npu_wfdma_take_rx(w, &p->fw, desc, 1536);
	if (ret) return ret;
	if (t > w->bar_size - 16 || readl(w->bar + t + 8) || readl(w->bar + t + 12))
		return -EBUSY;
	p->saved_tx_base[band] = readl(w->bar + t);
	p->saved_tx_count[band] = readl(w->bar + t + 4);
	p->saved_tx_cpu[band] = readl(w->bar + t + 8);
	ret = hg_radio_write(p, band, t, lower_32_bits(p->tx_desc_dma[band]));
	if (!ret) ret = hg_radio_write(p, band, t + 4, p->tx[band]->ring_size);
	if (!ret) ret = hg_radio_write(p, band, t + 8, 0);
	if (ret) return ret;
	cfg.radio_regs = pci_resource_start(p->pci[band], 0) + t;
	cfg.descriptors = lower_32_bits(p->tx_desc_dma[band]);
	cfg.txwi = lower_32_bits(p->txwi_dma[band]);
	cfg.count = p->tx[band]->ring_size;
	cfg.stride = p->stride;
	cfg.parse_offset = p->parse_offset;
	cfg.parse_length = p->parse_length;
	cfg.layout = p->tx_layout;
	cfg.token_first = HG_PPE_HOST_TOKEN_FIRST(band);
	cfg.token_count = 1024;
	return hg_npu_fw_configure_tx(&p->fw, band, &cfg);
}

int hg_mtwifi_npu_start(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p = hg_port(ad);
	struct _PCI_HIF_T *hif;
	u32 i, j, k;
	int ret;

	if (!p) return hg_mtwifi_npu_preflight(ad);
	mutex_lock(&p->life_lock);
	if (p->published || p->closing) { ret = -EBUSY; goto out; }
	p->stage = "arm";
	for (i = 0; i < 2; i++) {
		ret = hg_npu_backend_arm(p->backend[i]);
		if (ret) goto fail;
		p->armed[i] = true;
	}
	if (!try_module_get(THIS_MODULE)) { ret = -ENODEV; goto fail; }
	p->module_pin = true;
	p->stage = "stop-radio";
	chip_interrupt_disable(ad);
	/* No ISR may enqueue work after the task group has been drained. */
	hif_free_irq(ad->hdev_ctrl);
	hif_reset_task_group(ad->hdev_ctrl);
	for (i = 0; i < 2; i++) {
		ret = hg_npu_wfdma_stop(&p->dma[i]);
		if (ret) goto fail;
	}
	/* Sticky BEFORE the first external publication; errors retain pools. */
	p->stage = "publish-host";
	WRITE_ONCE(p->published, true);
	for (i = 0; i < 2; i++) {
		ret = hg_publish_host(p, i);
		if (ret) goto fail;
	}
	p->stage = "configure-pool";
	ret = hg_send(p, 0, WLAN_FUNC_SET_WAIT_PKT_BUF_ADDR, lower_32_bits(p->page_table_dma));
	if (!ret) ret = hg_send(p, 0, WLAN_FUNC_SET_WAIT_DRIVER_MODEL, HG_FW_MODEL_MT7916);
	if (!ret) ret = hg_send(p, 0, WLAN_FUNC_SET_WAIT_PCIE_PORT_TYPE, p->port_type);
	if (!ret) ret = hg_send(p, 0, WLAN_FUNC_SET_WAIT_IS_TEST_NOBA, 1);
	if (!ret) ret = hg_send(p, 0, WLAN_FUNC_SET_WAIT_IS_FORCE_TO_CPU, 1);
	if (ret) goto fail;
	p->stage = "configure-radio";
	for (i = 0; i < 2; i++) {
		ret = hg_configure_radio(p, i);
		if (ret) goto fail;
	}
	hif = hc_get_hif_ctrl(ad->hdev_ctrl);
	memcpy(p->saved_swq, hif->swq_to_tx_ring, sizeof(p->saved_swq));
	for (i = 0; i < DBDC_BAND_NUM; i++)
		for (j = 0; j < PACKET_TYPE_NUM; j++)
			for (k = 0; k < WMM_QUE_NUM; k++)
				if (hif->swq_to_tx_ring[i][j][k] == p->tx_res[0] ||
				    hif->swq_to_tx_ring[i][j][k] == p->tx_res[1])
					hif->swq_to_tx_ring[i][j][k] = p->slow_res;
	p->stage = "configure-ppe";
	ret = hg_ppe_start(p);
	if (ret) goto fail;
	p->stage = "start-workers";
	ret = hg_npu_fw_start(&p->fw);
	if (ret) goto fail;
	for (i = 0; i < 2; i++) {
		ret = hg_npu_backend_run(p->backend[i]);
		if (ret) goto fail;
	}
	ret = hg_npu_route_activate(p->route, &p->fw);
	if (ret) goto fail;
	ret = hif_init_task_group(ad->hdev_ctrl);
	if (ret) goto fail;
	ret = hif_register_irq(ad->hdev_ctrl);
	if (ret) goto fail;
	ret = airoha_ppe_dev_wlan_tx_gate(p->ppe_dev, true);
	if (ret) goto fail;
	hg_npu_ppe_gate_ingress(p->ppe, true);
	WRITE_ONCE(p->active, true);
	p->stage = "running";
	hg_reason(ad, "matched_ppe_active");
	queue_delayed_work(system_wq, &p->health, HZ);
	goto out;
fail:
	pr_err_ratelimited("HG_NPU start failed stage=%s error=%d published=%u\n", p->stage, ret, p->published);
	/* Failure after host publication is never a live PCI fallback. */
	if (p->published) hg_poison(p, "start_failed");
	for (i = 0; i < 2; i++) if (p->armed[i]) hg_npu_backend_pause(p->backend[i]);
	if (!p->published) { p->quiet = true; hg_reason(ad, "start_failed_before_publication"); }
out:
	mutex_unlock(&p->life_lock);
	return ret;
}

/* Stop new host submissions and drain real MAC TX-free before disabling its
 * event IRQ. WFDMA idle by itself does not end deferred TXP payload reads. */
int hg_mtwifi_npu_quiesce(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p = hg_port(ad);
	struct hg_npu_backend_state s;
	u32 i, n, saved_glo[2] = {0};
	int ret = 0, err;
	bool empty;

	if (!p) return 0;
	WRITE_ONCE(p->closing, true);
	WRITE_ONCE(p->active, false);
	hg_npu_route_deactivate(p->route);
	hg_npu_ppe_gate_ingress(p->ppe, false);
	cancel_delayed_work_sync(&p->health);
	mutex_lock(&p->life_lock);
	if (p->quiet) goto out;
	if (p->poisoned) { ret = -EIO; goto pause; }
	if (!p->published) goto pause;
	for (n = 0; n < 2000; n++) {
		empty = true;
		for (i = 0; i < 2; i++) {
			hg_npu_backend_get_state(p->backend[i], &s);
			if (s.io_error) { ret = s.io_error; goto pause; }
			if (s.tx.outstanding) empty = false;
		}
		if (empty) break;
		usleep_range(1000, 1500);
	}
	if (!empty) { ret = -ETIMEDOUT; goto pause; }
	ret = hg_ppe_stop(p);
	if (!ret) ret = hg_npu_fw_stop_workers(&p->fw);
pause:
	for (i = 0; i < 2; i++) {
		if (!p->armed[i]) continue;
		err = hg_npu_backend_pause(p->backend[i]);
		if (!ret && err) ret = err;
	}
	if (p->published) {
		chip_interrupt_disable(ad);
		for (i = 0; i < 2; i++) {
			saved_glo[i] = readl(p->dma[i].bar + p->dma[i].glo_cfg);
			err = hg_npu_wfdma_stop(&p->dma[i]);
			if (!ret && err) ret = err;
			/* Permanent detach, not a cold-index handback. */
			if (!ret) {
				err = hg_radio_write(p, i, p->rx[i]->hw_desc_base, 0);
				if (!err) err = hg_radio_write(p, i, p->rx[i]->hw_desc_base + 4, 0);
				if (!err) err = hg_radio_write(p, i, p->tx[i]->hw_desc_base, 0);
				if (!err) err = hg_radio_write(p, i, p->tx[i]->hw_desc_base + 4, 0);
				if (err) ret = err;
			}
		}
	}
	/* Command/event and CPU slow rings are still needed by normal MCU close.
	 * Owned data BASE/COUNT are now zero, so restarting global DMA cannot
	 * refer to the detached NPU allocations. Never restore after an error. */
	if (!ret && p->published) {
		for (i = 0; i < 2; i++) {
			u32 glo_readback;
			writel(saved_glo[i] & ~0x0aU, p->dma[i].bar + p->dma[i].glo_cfg);
			glo_readback = readl(p->dma[i].bar + p->dma[i].glo_cfg);
			if (glo_readback == ~0U || (glo_readback & ~0x0aU) != (saved_glo[i] & ~0x0aU)) ret = -EIO;
		}
	}
	if (ret) hg_poison(p, "stop_not_proven");
	else { p->quiet = true; hg_ppe_fold_stats(p); }
out:
	mutex_unlock(&p->life_lock);
	return ret;
}

/* Called only after the vendor IRQ is freed and tasklets are drained. */
int hg_mtwifi_npu_release(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p = hg_port(ad);
	u32 i;
	int ret;
	bool pin;

	if (!p) return 0;
	if (!p->quiet || p->poisoned) return -EBUSY;
	rcu_assign_pointer(ad->hg_npu_route, NULL);
	rcu_assign_pointer(ad->hg_npu_port, NULL);
	synchronize_rcu();
	for (i = 0; i < 2; i++) {
		if (!p->armed[i]) continue;
		ret = hg_npu_backend_mark_quiesced(p->backend[i]);
		if (ret) { hg_poison(p, "release_failed"); return ret; }
	}
	ret = hg_npu_route_free(p->route);
	if (ret) { hg_poison(p, "route_release_failed"); return ret; }
	p->route = NULL;
	for (i = 0; i < 2; i++) {
		ret = hg_npu_backend_free(p->backend[i]);
		if (ret) { hg_poison(p, "backend_release_failed"); return ret; }
		p->backend[i] = NULL;
	}
	ret = hg_npu_ppe_pause(p->ppe);
	if (!ret && p->ppe_published) ret = hg_npu_ppe_mark_quiesced(p->ppe);
	if (!ret) ret = hg_npu_ppe_free(p->ppe);
	if (ret) { hg_poison(p, "ppe_release_failed"); return ret; }
	airoha_ppe_put_dev(p->ppe_dev);
	hg_free_pools(p);
	airoha_npu_put(p->npu);
	pin = p->module_pin;
	WRITE_ONCE(ad->hg_npu_port, NULL);
	kfree(p);
	if (pin) module_put(THIS_MODULE);
	return 0;
}

bool hg_mtwifi_npu_owns_rx(void *adapter, unsigned int resource)
{
	struct hg_npu_port *p = hg_port(adapter);
	return p && READ_ONCE(p->published) &&
		(resource == p->rx_res[0] || resource == p->rx_res[1]);
}

unsigned int hg_mtwifi_npu_cpu_resource(void *adapter, unsigned int resource)
{
	struct hg_npu_port *p = hg_port(adapter);
	return p && READ_ONCE(p->published) &&
		(resource == p->tx_res[0] || resource == p->tx_res[1]) ? p->slow_res : resource;
}

int hg_mtwifi_npu_reset_guard(void *adapter)
{
	struct hg_npu_port *p = hg_port(adapter);
	if (!p || !READ_ONCE(p->published) || READ_ONCE(p->quiet)) return 0;
	hg_poison(p, "unexpected_radio_reset");
	return -EBUSY;
}

/* This fence may run with BH disabled. It waits only on NPU/radio descriptor
 * consumers, never a Linux IRQ, mailbox, TX-free event or sleeping lock. */
int hg_mtwifi_npu_peer_fence(void *adapter)
{
	struct hg_npu_port *p = hg_port(adapter);
	unsigned long flags;
	u32 i, n, cpu, dma;
	bool empty;
	int ret;

	if (!p || !READ_ONCE(p->published) || READ_ONCE(p->quiet)) return 0;
	if (READ_ONCE(p->poisoned)) return -EIO;
	spin_lock_irqsave(&p->peer_lock, flags);
	p->peer_fences++;
	hg_npu_ppe_invalidate_stations(p->ppe);
	if (p->peer_fences == 1) p->ppe_fence = hg_npu_ppe_request_fence(p->ppe);
	hg_npu_route_deactivate(p->route);
	spin_unlock_irqrestore(&p->peer_lock, flags);
	for (n = 0; n < 2000; n++) {
		empty = hg_npu_ppe_fence_acked(p->ppe, READ_ONCE(p->ppe_fence));
		for (i = 0; i < 2; i++) {
			ret = hg_npu_backend_host_tx_empty(p->backend[i]);
			if (ret < 0) goto fault;
			cpu = readl(p->dma[i].bar + p->tx[i]->hw_desc_base + 8);
			dma = readl(p->dma[i].bar + p->tx[i]->hw_desc_base + 12);
			if (cpu >= p->tx[i]->ring_size || dma >= p->tx[i]->ring_size) goto fault;
			if (!ret || cpu != dma) empty = false;
		}
		if (empty) return 0;
		udelay(10);
	}
fault:
	hg_poison(p, "peer_fence_failed");
	hg_mtwifi_npu_peer_unfence(adapter);
	return -EIO;
}

void hg_mtwifi_npu_peer_unfence(void *adapter)
{
	struct hg_npu_port *p = hg_port(adapter);
	unsigned long flags;
	if (!p || !READ_ONCE(p->published)) return;
	spin_lock_irqsave(&p->peer_lock, flags);
	if (p->peer_fences) p->peer_fences--;
	if (!p->peer_fences && READ_ONCE(p->active) && !READ_ONCE(p->closing) && !READ_ONCE(p->poisoned))
	{
		hg_npu_ppe_release_fence(p->ppe);
		hg_npu_route_resume(p->route);
	}
	spin_unlock_irqrestore(&p->peer_lock, flags);
}

bool hg_mtwifi_npu_can_tx(void *adapter, void *block)
{
	RTMP_ADAPTER *ad = adapter;
	TX_BLK *b = block;
	struct sk_buff *skb = b->pPacket;
	struct hg_npu_port *p = hg_port(ad);
	if (!p || !READ_ONCE(p->active) || READ_ONCE(p->closing) || READ_ONCE(p->poisoned) ||
	    READ_ONCE(p->peer_fences) || !b->wdev || !b->pMacEntry || !skb ||
	    !TX_BLK_TEST_FLAG(b, fTX_HDR_TRANS) || b->amsdu_state != TX_AMSDU_ID_NO ||
	    b->TotalFrameNum != 1 || b->FragIdx != TX_FRAG_ID_NO || b->MpduHeaderLen || b->HdrPadLen || b->hw_rsv_len ||
	    b->pSrcBufData != skb->data || b->SrcBufLen != skb->len ||
	    skb->len < 14 || skb->len > 3500 || is_multicast_ether_addr(skb->data) ||
	    RTMP_GET_PACKET_MGMT_PKT(skb) || RTMP_GET_PACKET_EAPOL(skb)) return false;
#ifdef CONFIG_ATE
	if (ATE_ON(ad)) return false;
#endif
	return HcGetBandByWdev(b->wdev) < 2;
}

int hg_mtwifi_npu_submit(void *adapter, void *block)
{
	RTMP_ADAPTER *ad = adapter;
	TX_BLK *b = block;
	struct hg_npu_port *p = hg_port(ad);
	if (!hg_mtwifi_npu_can_tx(ad, b)) return -EAGAIN;
	hg_ppe_cache(p, b);
	return hg_npu_route_submit(p->route, HcGetBandByWdev(b->wdev),
		b->pPacket, b->HeaderBuf, HG_NPU_TX_MT7916_META_LEN);
}

void hg_mtwifi_npu_status(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p = hg_port(ad);
	struct hg_npu_backend_state s;
	u32 i;
	pr_info("HG_NPU stage=transport offload=%s active=%u published=%u quiet=%u poisoned=%u reason=%s ppe_flows=experimental\n",
		p && READ_ONCE(p->active) ? "transport" : "disabled",
		p ? READ_ONCE(p->active) : 0, p ? READ_ONCE(p->published) : 0,
		p ? READ_ONCE(p->quiet) : 0, READ_ONCE(hg_npu_poisoned),
		ad->hg_npu_reason[0] ? ad->hg_npu_reason : "not_prepared");
	if (!p) return;
	{
		struct hg_npu_ppe_stats ps;
		hg_npu_ppe_get_stats(p->ppe, &ps);
		pr_info("HG_NPU stage=ppe active=%u ingress=%llu tx=%u returned=%u slow=%u rx_live=%u tx_live=%u pending=%u fault=%u error=%d\n",
			p->ppe_active, ps.ingress, ps.firmware_tx, ps.returned, ps.slow, ps.rx_live, ps.tx_live, ps.pending, ps.fault, ps.error);
	}
	for (i = 0; i < 2; i++) {
		if (!p->backend[i]) continue;
		hg_npu_backend_get_state(p->backend[i], &s);
		pr_info("HG_NPU stage=transport-band band=%u running=%u io_error=%d rx=%llu tx=%llu completed=%llu outstanding=%u\n",
			i, s.running, s.io_error, s.rx.packets, s.tx.submitted, s.tx.completed, s.tx.outstanding);
	}
}

static void hg_health(struct work_struct *work)
{
	struct hg_npu_port *p = container_of(to_delayed_work(work), struct hg_npu_port, health);
	struct hg_npu_fw_status s;
	struct hg_npu_backend_state b;
	u32 i;
	int ret;
	struct hg_npu_ppe_stats ps;
	mutex_lock(&p->life_lock);
	if (!READ_ONCE(p->active) || READ_ONCE(p->closing)) goto out;
	ret = hg_npu_fw_query(p->npu, &s);
	if (!ret && (s.epoch != p->fw.epoch || !s.running || s.retired || !(s.capabilities & HG_FW_CAP_TX_READY)))
		ret = -EPROTO;
	for (i = 0; i < 2; i++) {
		hg_npu_backend_get_state(p->backend[i], &b);
		if (b.io_error && !ret) ret = b.io_error;
	}
	hg_npu_ppe_get_stats(p->ppe, &ps);
	if (!ret && (ps.error || ps.fault)) ret = ps.error ? ps.error : -EPROTO;
	if (ret) {
		hg_poison(p, "health_check_failed");
		for (i = 0; i < 2; i++) hg_npu_backend_pause(p->backend[i]);
	} else queue_delayed_work(system_wq, &p->health, HZ);
out:
	mutex_unlock(&p->life_lock);
}


bool hg_mtwifi_npu_transport(void *adapter)
{
	struct hg_npu_port *p = hg_port(adapter);
	return p && READ_ONCE(p->published);
}

/* Serialize data and management writers with the original PCI completion/
 * CTXD flush lock. Header construction uses TX_BLK's private 128-byte buffer.
 * A negative result occurs BEFORE software token allocation or DMA mapping. */
int hg_mtwifi_npu_cpu_begin(void *adapter, void *block, unsigned long *flags)
{
	RTMP_ADAPTER *ad = adapter;
	TX_BLK *b = block;
	struct hg_npu_port *p = hg_port(ad);
	struct _PCI_HIF_T *hif;
	struct hif_pci_tx_ring *ring;
	u32 next;

	if (!p || !READ_ONCE(p->published)) return 0;
	if (READ_ONCE(p->poisoned)) return -EIO;
	b->resource_idx = hg_mtwifi_npu_cpu_resource(ad, b->resource_idx);
	hif = hc_get_hif_ctrl(ad->hdev_ctrl);
	ring = pci_get_tx_ring_by_ridx(hif, b->resource_idx);
	RTMP_IRQ_LOCK(&ring->tx_lock, *flags);
	next = (ring->TxCpuIdx + 1) % ring->ring_size;
	if (next == ring->TxSwFreeIdx) {
		RTMP_IRQ_UNLOCK(&ring->tx_lock, *flags);
		return -ENOSPC;
	}
	return 1;
}

void hg_mtwifi_npu_cpu_end(void *adapter, void *block, unsigned long flags)
{
	RTMP_ADAPTER *ad = adapter;
	TX_BLK *b = block;
	struct _PCI_HIF_T *hif = hc_get_hif_ctrl(ad->hdev_ctrl);
	struct hif_pci_tx_ring *ring = pci_get_tx_ring_by_ridx(hif, b->resource_idx);
	RTMP_IRQ_UNLOCK(&ring->tx_lock, flags);
}

/* The provider reference used by TC blocks survives interface down/up. The
 * adapter is released only after all its netdevs have been unregistered. */
static DEFINE_MUTEX(hg_ppe_owner_lock);

static struct airoha_ppe_dev *hg_ppe_owner(RTMP_ADAPTER *ad)
{
	POS_COOKIE cookie = (POS_COOKIE)ad->OS_Cookie;
	struct airoha_ppe_dev *owner;
	mutex_lock(&hg_ppe_owner_lock);
	owner = ad->hg_npu_ppe_owner;
	if (!owner && cookie && cookie->pci_dev) {
		owner = airoha_ppe_get_dev(&cookie->pci_dev->dev);
		if (IS_ERR(owner)) owner = NULL;
		if (owner) ad->hg_npu_ppe_owner = owner;
	}
	mutex_unlock(&hg_ppe_owner_lock);
	return owner;
}

void hg_mtwifi_npu_adapter_free(void *adapter)
{
	RTMP_ADAPTER *ad = adapter;
	struct airoha_ppe_dev *owner;
	mutex_lock(&hg_ppe_owner_lock);
	owner = ad->hg_npu_ppe_owner;
	ad->hg_npu_ppe_owner = NULL;
	mutex_unlock(&hg_ppe_owner_lock);
	if (owner) airoha_ppe_put_dev(owner);
}

static bool hg_primary(struct wifi_dev *wdev)
{
	return wdev && wdev->if_dev && wdev->wdev_type == WDEV_TYPE_AP &&
		(!strcmp(wdev->if_dev->name, "ra0") || !strcmp(wdev->if_dev->name, "rai0"));
}

static struct wifi_dev *hg_primary_band(RTMP_ADAPTER *ad, u32 band)
{
	u32 i;
	for (i = 0; i < WDEV_NUM_MAX; i++) {
		struct wifi_dev *w = READ_ONCE(ad->wdev_list[i]);
		if (hg_primary(w) && HcGetBandByWdev(w) == band) return w;
	}
	return NULL;
}

static bool hg_peer_authorized(RTMP_ADAPTER *ad, MAC_TABLE_ENTRY *e, struct wifi_dev *w)
{
	return e && e->wdev == w && IS_ENTRY_CLIENT(e) && e->Sst == SST_ASSOC &&
		e->wcid < HG_PPE_STATION_COUNT && VALID_UCAST_ENTRY_WCID(ad, e->wcid) &&
		ad->tr_ctl.tr_entry[e->tr_tb_idx].PortSecured == WPA_802_1X_PORT_SECURED;
}

int hg_mtwifi_npu_setup_tc(struct net_device *dev, enum tc_setup_type type, void *data)
{
	RTMP_ADAPTER *ad = RTMP_OS_NETDEV_GET_PRIV(dev);
	struct airoha_ppe_dev *owner;
	if (!ad || type != TC_SETUP_BLOCK ||
	    (strcmp(dev->name, "ra0") && strcmp(dev->name, "rai0"))) return -EOPNOTSUPP;
	owner = hg_ppe_owner(ad);
	return owner ? airoha_ppe_dev_setup_tc_block_cb(owner, data) : -EOPNOTSUPP;
}

int hg_mtwifi_npu_forward_path(struct net_device_path_ctx *ctx, struct net_device_path *path)
{
	RTMP_ADAPTER *ad = RTMP_OS_NETDEV_GET_PRIV((struct net_device *)ctx->dev);
	struct hg_npu_port *p;
	struct wifi_dev *w;
	MAC_TABLE_ENTRY *e;
	unsigned long flags;
	u32 band, wcid;
	int ret = -EOPNOTSUPP;
	if (!ad || ctx->num_vlans || is_multicast_ether_addr(ctx->daddr)) return ret;
	rcu_read_lock();
	p = rcu_dereference(ad->hg_npu_port);
	if (!p || !READ_ONCE(p->active) || READ_ONCE(p->closing) || READ_ONCE(p->poisoned)) goto out;
	RTMP_IRQ_LOCK(&ad->MacTabLock, flags);
	e = MacTableLookup(ad, ctx->daddr);
	w = e ? e->wdev : NULL;
	if (!hg_primary(w) || w->if_dev != ctx->dev || !hg_peer_authorized(ad, e, w)) goto unlock;
	band = HcGetBandByWdev(w); wcid = e->wcid;
	if (band > 1 || !hg_npu_ppe_station_ready(p->ppe, wcid, band, w->bss_info_argument.ucBssIndex, ctx->daddr)) goto unlock;
	memset(path, 0, sizeof(*path));
	path->type = DEV_PATH_MTK_WDMA;
	path->dev = ctx->dev;
	path->mtk_wdma.wdma_idx = band;
	path->mtk_wdma.wcid = wcid;
	path->mtk_wdma.bss = w->bss_info_argument.ucBssIndex;
	path->mtk_wdma.queue = 0;
	path->mtk_wdma.amsdu = 0;
	ctx->dev = NULL;
	ret = 0;
unlock:
	RTMP_IRQ_UNLOCK(&ad->MacTabLock, flags);
out:
	rcu_read_unlock();
	return ret;
}

bool hg_mtwifi_npu_ingress(void *adapter, void *device, struct sk_buff *skb)
{
	RTMP_ADAPTER *ad = adapter;
	struct wifi_dev *w = device;
	struct hg_npu_port *p;
	MAC_TABLE_ENTRY *e;
	unsigned long flags;
	u32 wcid = ~0U, band;
	bool owned = false;
	if (!hg_primary(w) || !skb || skb->len < ETH_HLEN || skb_is_nonlinear(skb) ||
	    skb_vlan_tag_present(skb)) return false;
	band = HcGetBandByWdev(w);
	if (band > 1) return false;
	rcu_read_lock();
	p = rcu_dereference(ad->hg_npu_port);
	if (!p || !READ_ONCE(p->active) || READ_ONCE(p->closing) || READ_ONCE(p->poisoned)) goto out;
	RTMP_IRQ_LOCK(&ad->MacTabLock, flags);
	e = MacTableLookup(ad, skb->data + ETH_ALEN);
	if (hg_peer_authorized(ad, e, w)) wcid = e->wcid;
	RTMP_IRQ_UNLOCK(&ad->MacTabLock, flags);
	if (wcid != ~0U) owned = !hg_npu_ppe_ingress(p->ppe, skb, band, w->bss_info_argument.ucBssIndex, wcid);
out:
	rcu_read_unlock();
	return owned;
}

/* Called before RMAC parsing. RX3 already passed vendor security and BA;
 * TX2 is an already forwarded Ethernet frame and must not enter IP routing
 * again. Every consumed branch owns the skb, including teardown drops. */
bool hg_mtwifi_npu_ppe_receive(void *adapter, struct sk_buff *skb, u32 info, u32 data)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p;
	struct wifi_dev *w;
	u32 kind = data & 3, band = HG_PPE_DATA_BAND(data), bss = HG_PPE_DATA_BSS(data);
	u16 hash = info & 0xffff;
	if (kind != HG_PPE_RX_ETHERNET && kind != HG_PPE_TX_SLOW) return false;
	rcu_read_lock();
	p = rcu_dereference(ad->hg_npu_port);
	w = hg_primary_band(ad, band);
	if (!p || !READ_ONCE(p->active) || READ_ONCE(p->closing) || READ_ONCE(p->poisoned) ||
	    !w || w->bss_info_argument.ucBssIndex != bss || !netif_running(w->if_dev) || skb->len < ETH_HLEN) goto drop;
	skb->dev = w->if_dev;
	skb->priority = (data >> 10) & 7;
	skb_reset_mac_header(skb);
	if (kind == HG_PPE_RX_ETHERNET) {
		if (((info >> 16) & 31) == PPE_CPU_REASON_HIT_UNBIND_RATE_REACHED)
			airoha_ppe_dev_check_skb(p->ppe_dev, skb, hash, true);
		skb_set_hash(skb, hash, PKT_HASH_TYPE_L4);
		RTMP_SET_PACKET_WDEV(skb, w->wdev_idx);
		/* Bypass the outer ingress hook: the packet already visited PPE. */
		announce_802_3_packet(ad, skb, OPMODE_AP);
	} else {
		skb->protocol = eth_hdr(skb)->h_proto;
		dev_queue_xmit(skb);
	}
	rcu_read_unlock();
	return true;
drop:
	rcu_read_unlock();
	dev_kfree_skb_any(skb);
	return true;
}

int hg_mtwifi_npu_ppe_tx_done(void *adapter, u32 token)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_port *p;
	int owned = 0;
	rcu_read_lock();
	p = rcu_dereference(ad->hg_npu_port);
	if (p && p->ppe) owned = hg_npu_ppe_tx_done(p->ppe, token);
	rcu_read_unlock();
	return owned;
}

static void hg_ppe_cache(struct hg_npu_port *p, TX_BLK *b)
{
	unsigned long flags;
	struct wifi_dev *w = b->wdev;
	if (!hg_primary(w) || b->UserPriority || !hg_peer_authorized(p->ad, b->pMacEntry, w) ||
	    !ether_addr_equal(((struct sk_buff *)b->pPacket)->data, b->pMacEntry->Addr)) return;
	spin_lock_irqsave(&p->peer_lock, flags);
	if (!p->peer_fences && p->active && !p->closing && !p->poisoned)
		hg_npu_ppe_publish_station(p->ppe, b->pMacEntry->wcid, HcGetBandByWdev(w),
			w->bss_info_argument.ucBssIndex, b->pMacEntry->Addr, b->HeaderBuf, 32);
	spin_unlock_irqrestore(&p->peer_lock, flags);
}

static int hg_ppe_mail(struct hg_npu_port *p, u32 command, void *data, u32 bytes, bool get)
{
	return get ? airoha_npu_wlan_get_msg(p->npu, 0, (enum airoha_npu_wlan_get_cmd)command, data, bytes, GFP_KERNEL) :
		airoha_npu_wlan_send_msg(p->npu, 0, (enum airoha_npu_wlan_set_cmd)command, data, bytes, GFP_KERNEL);
}

static int hg_ppe_status(struct hg_npu_port *p, struct hg_npu_ppe_status *s)
{
	int ret = hg_ppe_mail(p, HG_PPE_GET, s, sizeof(*s), true);
	if (!ret && (s->magic != HG_PPE_MAGIC || s->epoch != p->fw.epoch || s->fault)) ret = -EPROTO;
	return ret;
}

static int hg_ppe_start(struct hg_npu_port *p)
{
	struct hg_npu_ppe_config config;
	struct hg_npu_ppe_status status;
	u32 run = 1;
	int ret = hg_npu_ppe_mark_live(p->ppe);
	if (ret) return ret;
	p->ppe_published = true; /* Any mailbox timeout may have published DMA. */
	hg_npu_ppe_get_config(p->ppe, &config);
	ret = hg_ppe_mail(p, HG_PPE_SET, &config, sizeof(config), false);
	if (!ret) ret = hg_ppe_mail(p, HG_PPE_RUN_SET, &run, sizeof(run), false);
	if (!ret) ret = hg_ppe_status(p, &status);
	if (!ret && !status.ready) ret = -EPROTO;
	if (!ret) p->ppe_active = true;
	return ret;
}

static int hg_ppe_stop(struct hg_npu_port *p)
{
	struct hg_npu_ppe_status status;
	u32 run, n, request;
	int ret;
	if (!p->ppe_published) return 0;
	ret = airoha_ppe_dev_wlan_tx_gate(p->ppe_dev, false);
	if (ret) return ret;
	for (n = 0; n < 2000; n++) {
		ret = hg_npu_ppe_pending(p->ppe);
		if (ret < 0) return ret;
		if (!ret) break;
		usleep_range(1000, 1500);
	}
	if (ret) return -ETIMEDOUT;
	request = hg_npu_ppe_request_fence(p->ppe);
	for (n = 0; n < 2000 && !hg_npu_ppe_fence_acked(p->ppe, request); n++) usleep_range(1000, 1500);
	if (!hg_npu_ppe_fence_acked(p->ppe, request)) return -ETIMEDOUT;
	run = 0;
	ret = hg_ppe_mail(p, HG_PPE_RUN_SET, &run, sizeof(run), false);
	if (ret) return ret;
	for (n = 0; n < 2000; n++) {
		ret = hg_ppe_status(p, &status);
		if (ret) return ret;
		if (!status.rx_live && !status.tx_live) break;
		usleep_range(1000, 1500);
	}
	if (status.rx_live || status.tx_live) return -ETIMEDOUT;
	run = 2;
	ret = hg_ppe_mail(p, HG_PPE_RUN_SET, &run, sizeof(run), false);
	if (!ret) ret = hg_ppe_status(p, &status);
	if (!ret && (status.ready || status.tdma_flags)) ret = -EPROTO;
	if (!ret) p->ppe_active = false;
	return ret;
}

void hg_mtwifi_npu_add_stats(void *adapter, unsigned int index, void *statistics)
{
	RTMP_ADAPTER *ad = adapter;
	RT_CMD_STATS *stats = statistics;
	struct hg_npu_port *p;
	struct hg_npu_ppe_stats ps;
	struct wifi_dev *w;
	unsigned long flags;
	u32 band;
	if (index >= MAX_MBSSID_NUM(ad)) return;
	w = &ad->ApCfg.MBSSID[index].wdev;
	if (!hg_primary(w)) return;
	band = HcGetBandByWdev(w);
	if (band > 1) return;
	rcu_read_lock();
	p = rcu_dereference(ad->hg_npu_port);
	if (!p) goto out;
	spin_lock_irqsave(&p->peer_lock, flags);
	hg_npu_ppe_get_stats(p->ppe, &ps);
	if (!p->stats_folded && ps.firmware_stats_valid) {
		stats->tx_packets += ps.tx_packets[band];
		stats->tx_bytes += ps.tx_bytes[band];
	}
	spin_unlock_irqrestore(&p->peer_lock, flags);
out:
	rcu_read_unlock();
}

static void hg_ppe_fold_stats(struct hg_npu_port *p)
{
	struct hg_npu_ppe_stats ps;
	unsigned long flags;
	u32 band;
	spin_lock_irqsave(&p->peer_lock, flags);
	hg_npu_ppe_get_stats(p->ppe, &ps);
	if (!p->stats_folded && ps.firmware_stats_valid) {
		for (band = 0; band < 2; band++) {
			struct wifi_dev *w = hg_primary_band(p->ad, band);
			if (!w || w->func_idx >= MAX_MBSSID_NUM(p->ad)) continue;
			p->ad->ApCfg.MBSSID[w->func_idx].TxCount += ps.tx_packets[band];
			p->ad->ApCfg.MBSSID[w->func_idx].TransmittedByteCount += ps.tx_bytes[band];
		}
		p->stats_folded = true;
	}
	spin_unlock_irqrestore(&p->peer_lock, flags);
}

#endif
