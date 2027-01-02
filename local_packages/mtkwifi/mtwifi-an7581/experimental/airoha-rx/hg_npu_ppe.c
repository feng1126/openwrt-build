// SPDX-License-Identifier: GPL-2.0-only
/* Coherent PPE channels; firmware/TDMA activation is a separate lifecycle. */
#include <linux/atomic.h>
#include <linux/dma-mapping.h>
#include <linux/err.h>
#include <linux/etherdevice.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/workqueue.h>
#include "hg_npu_fw_abi.h"
#include "hg_npu_ppe.h"
#include "hg_npu_ppe_packet.h"

struct hg_ppe_buffer { void *cpu; dma_addr_t dma; };
struct hg_npu_ppe {
	struct device *device;
	struct hg_npu_ppe_control *control;
	struct hg_npu_ppe_ingress *ingress;
	struct hg_npu_ppe_completion *completions;
	struct hg_npu_ppe_station *stations;
	__le32 *buffer_table;
	dma_addr_t control_dma, ingress_dma, completion_dma, stations_dma, table_dma;
	struct hg_ppe_buffer payload[HG_PPE_INGRESS_COUNT];
	struct hg_ppe_buffer buffers[HG_PPE_BUFFER_COUNT];
	struct sk_buff *owned[HG_PPE_INGRESS_COUNT];
	struct hg_npu_ppe_stats stats;
	struct delayed_work reap;
	spinlock_t ingress_lock, completion_lock, station_lock;
	atomic_t error;
	u32 epoch, producer, reclaimed, done_producer, generation, fence_generation;
	bool live, accepting, paused, quiesced, module_pin;
};

static_assert(sizeof(struct hg_npu_ppe_station) == 128);
static_assert(sizeof(struct hg_npu_ppe_control) == 256);
static_assert(sizeof(struct hg_npu_ppe_ingress) == 16);
static_assert(sizeof(struct hg_npu_ppe_completion) == 8);
static_assert(sizeof(struct hg_npu_ppe_config) == HG_PPE_CONFIG_WORDS * 4);

static bool hg_ppe_dma_valid(dma_addr_t address, size_t bytes)
{
	return !(address & 3) && address >= 0x80000000ULL &&
		address < 0xc0000000ULL && bytes <= 0xc0000000ULL - address;
}

static void hg_ppe_error(struct hg_npu_ppe *p, int error)
{
	atomic_cmpxchg(&p->error, 0, error);
}

/* ingress_lock held. Consumer publication acknowledges the complete firmware
 * copy into its own RX page; it does not acknowledge the later PPE operation. */
static int hg_ppe_reclaim(struct hg_npu_ppe *p)
{
	u32 consumer = le32_to_cpu(READ_ONCE(p->control->ingress_consumer));
	u32 available = (p->producer + HG_PPE_INGRESS_COUNT - p->reclaimed) % HG_PPE_INGRESS_COUNT;
	u32 done;

	if (consumer >= HG_PPE_INGRESS_COUNT) goto invalid;
	done = (consumer + HG_PPE_INGRESS_COUNT - p->reclaimed) % HG_PPE_INGRESS_COUNT;
	if (done > available) goto invalid;
	dma_rmb();
	while (p->reclaimed != consumer) {
		u32 slot = p->reclaimed;
		if (!p->owned[slot]) goto invalid;
		dev_kfree_skb_any(p->owned[slot]);
		p->owned[slot] = NULL;
		p->reclaimed = (slot + 1) % HG_PPE_INGRESS_COUNT;
		p->stats.released++;
		p->stats.pending--;
	}
	return 0;
invalid:
	hg_ppe_error(p, -EPROTO);
	return -EPROTO;
}

static void hg_ppe_reap_work(struct work_struct *work)
{
	struct hg_npu_ppe *p = container_of(to_delayed_work(work), struct hg_npu_ppe, reap);
	bool more = false;

	spin_lock_bh(&p->ingress_lock);
	if (p->live && !p->paused && !atomic_read(&p->error)) {
		if (!hg_ppe_reclaim(p)) more = p->stats.pending != 0;
		if (le32_to_cpu(READ_ONCE(p->control->fault))) hg_ppe_error(p, -EIO);
	}
	spin_unlock_bh(&p->ingress_lock);
	if (more && !READ_ONCE(p->paused) && !atomic_read(&p->error))
		queue_delayed_work(system_wq, &p->reap, msecs_to_jiffies(1));
}

static void *hg_ppe_allocate(struct hg_npu_ppe *p, size_t bytes, dma_addr_t *dma)
{
	void *cpu = dma_alloc_coherent(p->device, bytes, dma, GFP_KERNEL);
	if (!cpu) return NULL;
	if (!hg_ppe_dma_valid(*dma, bytes)) {
		dma_free_coherent(p->device, bytes, cpu, *dma);
		return NULL;
	}
	memset(cpu, 0, bytes);
	return cpu;
}

struct hg_npu_ppe *hg_npu_ppe_alloc(struct device *device, u32 epoch)
{
	struct hg_npu_ppe *p;
	u32 i;

	if (!device || !epoch) return ERR_PTR(-EINVAL);
	p = kzalloc(sizeof(*p), GFP_KERNEL);
	if (!p) return ERR_PTR(-ENOMEM);
	p->device = device;
	p->epoch = epoch;
	p->generation = 1;
	spin_lock_init(&p->ingress_lock);
	spin_lock_init(&p->completion_lock);
	spin_lock_init(&p->station_lock);
	atomic_set(&p->error, 0);
	INIT_DELAYED_WORK(&p->reap, hg_ppe_reap_work);
	p->control = hg_ppe_allocate(p, sizeof(*p->control), &p->control_dma);
	p->ingress = hg_ppe_allocate(p, sizeof(*p->ingress) * HG_PPE_INGRESS_COUNT, &p->ingress_dma);
	p->completions = hg_ppe_allocate(p, sizeof(*p->completions) * HG_PPE_COMPLETION_COUNT, &p->completion_dma);
	p->stations = hg_ppe_allocate(p, sizeof(*p->stations) * HG_PPE_STATION_COUNT, &p->stations_dma);
	p->buffer_table = hg_ppe_allocate(p, sizeof(*p->buffer_table) * HG_PPE_BUFFER_COUNT, &p->table_dma);
	if (!p->control || !p->ingress || !p->completions || !p->stations || !p->buffer_table) goto fail;
	p->control->epoch = cpu_to_le32(epoch);
	for (i = 0; i < HG_PPE_INGRESS_COUNT; i++) {
		p->payload[i].cpu = hg_ppe_allocate(p, HG_PPE_BUFFER_BYTES, &p->payload[i].dma);
		if (!p->payload[i].cpu) goto fail;
		p->ingress[i].address = cpu_to_le32(lower_32_bits(p->payload[i].dma));
	}
	for (i = 0; i < HG_PPE_BUFFER_COUNT; i++) {
		p->buffers[i].cpu = hg_ppe_allocate(p, HG_PPE_BUFFER_BYTES, &p->buffers[i].dma);
		if (!p->buffers[i].cpu) goto fail;
		p->buffer_table[i] = cpu_to_le32(lower_32_bits(p->buffers[i].dma));
	}
	dma_wmb();
	return p;
fail:
	hg_npu_ppe_free(p);
	return ERR_PTR(-ENOMEM);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_alloc);

void hg_npu_ppe_get_config(struct hg_npu_ppe *p, struct hg_npu_ppe_config *config)
{
	memset(config, 0, sizeof(*config));
	config->magic = HG_PPE_MAGIC;
	config->abi = HG_FW_ABI;
	config->epoch = p->epoch;
	config->control = lower_32_bits(p->control_dma);
	config->ingress = lower_32_bits(p->ingress_dma);
	config->ingress_count = HG_PPE_INGRESS_COUNT;
	config->capacity = HG_PPE_BUFFER_BYTES;
	config->buffers = lower_32_bits(p->table_dma);
	config->buffer_count = HG_PPE_BUFFER_COUNT;
	config->stations = lower_32_bits(p->stations_dma);
	config->station_count = HG_PPE_STATION_COUNT;
	config->completions = lower_32_bits(p->completion_dma);
	config->completion_count = HG_PPE_COMPLETION_COUNT;
	config->tdma_count = HG_PPE_TDMA_COUNT;
	config->token_first0 = HG_PPE_TOKEN_FIRST(0);
	config->token_first1 = HG_PPE_TOKEN_FIRST(1);
	config->token_count = HG_PPE_TOKEN_COUNT;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_get_config);

int hg_npu_ppe_mark_live(struct hg_npu_ppe *p)
{
	if (!p || p->live) return -EINVAL;
	if (!try_module_get(THIS_MODULE)) return -ENODEV;
	p->module_pin = true;
	p->live = true;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_mark_live);

void hg_npu_ppe_gate_ingress(struct hg_npu_ppe *p, bool enable)
{
	if (!p) return;
	spin_lock_bh(&p->ingress_lock);
	p->accepting = enable && p->live && !p->paused && !atomic_read(&p->error);
	spin_unlock_bh(&p->ingress_lock);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_gate_ingress);

int hg_npu_ppe_ingress(struct hg_npu_ppe *p, struct sk_buff *skb, u32 band, u32 bss, u32 wcid)
{
	u32 slot, next, available;
	u8 header[128];
	int ret;

	if (!p || !skb || skb->len < ETH_HLEN || skb->len > HG_PPE_BUFFER_BYTES ||
	    band > 1 || bss > 127 || !wcid || wcid >= HG_PPE_STATION_COUNT || skb->mark || skb->priority > 7)
		return -EINVAL;
	available = min_t(u32, skb->len, sizeof(header));
	if (skb_copy_bits(skb, 0, header, available) || !hg_ppe_packet_supported(header, skb->len, available))
		return -EOPNOTSUPP;
	spin_lock_bh(&p->ingress_lock);
	ret = atomic_read(&p->error);
	if (ret) goto out;
	if (!p->accepting || !p->live || p->paused) { ret = -ESHUTDOWN; goto out; }
	ret = hg_ppe_reclaim(p);
	if (ret) goto out;
	slot = p->producer;
	next = (slot + 1) % HG_PPE_INGRESS_COUNT;
	if (next == p->reclaimed) { p->stats.full++; ret = -ENOSPC; goto out; }
	if (p->owned[slot]) { hg_ppe_error(p, -EPROTO); ret = -EPROTO; goto out; }
	ret = skb_copy_bits(skb, 0, p->payload[slot].cpu, skb->len);
	if (ret) goto out;
	p->ingress[slot].metadata = cpu_to_le32(band | (bss << 8) | (wcid << 16));
	p->ingress[slot].priority = cpu_to_le32(skb->priority);
	p->owned[slot] = skb;
	dma_wmb();
	WRITE_ONCE(p->ingress[slot].ctrl, cpu_to_le32((skb->len << 16) | 1));
	dma_wmb();
	p->producer = next;
	WRITE_ONCE(p->control->ingress_producer, cpu_to_le32(next));
	p->stats.ingress++;
	p->stats.bytes += skb->len;
	p->stats.pending++;
	queue_delayed_work(system_wq, &p->reap, msecs_to_jiffies(1));
	ret = 0;
out:
	spin_unlock_bh(&p->ingress_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_ingress);

int hg_npu_ppe_tx_done(struct hg_npu_ppe *p, u32 token)
{
	u32 band, consumer, next, slot;
	for (band = 0; band < 2; band++)
		if (token >= HG_PPE_TOKEN_FIRST(band) && token - HG_PPE_TOKEN_FIRST(band) < HG_PPE_TOKEN_COUNT) break;
	if (band == 2) return 0;
	if (!p) return 1;
	spin_lock_bh(&p->completion_lock);
	if (!p->live || p->paused || atomic_read(&p->error)) { p->stats.invalid_completions++; goto out; }
	consumer = le32_to_cpu(READ_ONCE(p->control->done_consumer));
	if (consumer >= HG_PPE_COMPLETION_COUNT) { hg_ppe_error(p, -EPROTO); goto out; }
	slot = p->done_producer;
	next = (slot + 1) % HG_PPE_COMPLETION_COUNT;
	if (next == consumer) { hg_ppe_error(p, -ENOSPC); goto out; }
	p->completions[slot].token = cpu_to_le32(token);
	p->completions[slot].epoch = cpu_to_le32(p->epoch);
	dma_wmb();
	p->done_producer = next;
	WRITE_ONCE(p->control->done_producer, cpu_to_le32(next));
	p->stats.completions++;
out:
	spin_unlock_bh(&p->completion_lock);
	return 1;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_tx_done);

int hg_npu_ppe_publish_station(struct hg_npu_ppe *p, u32 wcid, u32 band, u32 bss,
	const u8 *address, const void *metadata, u32 overhead)
{
	struct hg_npu_ppe_station *s;
	u32 sequence;
	int ret = 0;
	if (!p || !address || !metadata || !is_valid_ether_addr(address) || band > 1 ||
	    bss > 127 || !wcid || wcid >= HG_PPE_STATION_COUNT || overhead != 32) return -EINVAL;
	spin_lock_bh(&p->station_lock);
	if (!p->live || p->paused || atomic_read(&p->error)) { ret = -ESHUTDOWN; goto out; }
	s = &p->stations[wcid];
	sequence = le32_to_cpu(READ_ONCE(s->sequence));
	sequence = (sequence & 1) ? sequence : sequence + 1;
	if (sequence >= 0xfffffffdU) { ret = -EOVERFLOW; goto out; }
	WRITE_ONCE(s->sequence, cpu_to_le32(sequence));
	dma_wmb();
	s->generation = cpu_to_le32(p->generation);
	s->flags = cpu_to_le32(HG_PPE_STATION_AUTHORIZED);
	s->wcid = cpu_to_le32(wcid);
	s->band = cpu_to_le32(band);
	s->bss = cpu_to_le32(bss);
	memcpy(s->address, address, ETH_ALEN);
	memcpy(s->metadata, metadata, sizeof(s->metadata));
	s->overhead = cpu_to_le32(overhead);
	dma_wmb();
	WRITE_ONCE(s->sequence, cpu_to_le32(sequence + 1));
	dma_wmb();
out:
	spin_unlock_bh(&p->station_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_publish_station);

bool hg_npu_ppe_station_ready(struct hg_npu_ppe *p, u32 wcid, u32 band, u32 bss, const u8 *address)
{
	struct hg_npu_ppe_station *s;
	u32 sequence;
	bool ready = false;
	if (!p || !address || !wcid || wcid >= HG_PPE_STATION_COUNT || atomic_read(&p->error)) return false;
	spin_lock_bh(&p->station_lock);
	s = &p->stations[wcid];
	sequence = le32_to_cpu(READ_ONCE(s->sequence));
	if (sequence && !(sequence & 1) && le32_to_cpu(s->generation) == p->generation &&
	    le32_to_cpu(s->flags) == HG_PPE_STATION_AUTHORIZED &&
	    le32_to_cpu(s->band) == band && le32_to_cpu(s->bss) == bss &&
	    ether_addr_equal(s->address, address)) ready = true;
	spin_unlock_bh(&p->station_lock);
	return ready;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_station_ready);

void hg_npu_ppe_invalidate_stations(struct hg_npu_ppe *p)
{
	u32 i, sequence;
	if (!p) return;
	spin_lock_bh(&p->station_lock);
	if (++p->generation == 0) hg_ppe_error(p, -EOVERFLOW);
	for (i = 0; i < HG_PPE_STATION_COUNT; i++) {
		sequence = le32_to_cpu(READ_ONCE(p->stations[i].sequence));
		if (!(sequence & 1)) WRITE_ONCE(p->stations[i].sequence, cpu_to_le32(sequence + 1));
	}
	dma_wmb();
	spin_unlock_bh(&p->station_lock);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_invalidate_stations);

u32 hg_npu_ppe_request_fence(struct hg_npu_ppe *p)
{
	u32 request;
	if (!p || !p->live || p->paused || atomic_read(&p->error)) return 0;
	spin_lock_bh(&p->station_lock);
	request = ++p->fence_generation;
	if (!request) hg_ppe_error(p, -EOVERFLOW);
	dma_wmb();
	WRITE_ONCE(p->control->fence_request, cpu_to_le32(request));
	dma_wmb();
	spin_unlock_bh(&p->station_lock);
	return request;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_request_fence);

bool hg_npu_ppe_fence_acked(struct hg_npu_ppe *p, u32 request)
{
	if (!p || !request || atomic_read(&p->error)) return false;
	if (le32_to_cpu(READ_ONCE(p->control->fence_ack)) != request) return false;
	dma_rmb();
	return true;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_fence_acked);

void hg_npu_ppe_release_fence(struct hg_npu_ppe *p)
{
	if (!p) return;
	spin_lock_bh(&p->station_lock);
	dma_wmb();
	WRITE_ONCE(p->control->fence_request, 0);
	dma_wmb();
	spin_unlock_bh(&p->station_lock);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_release_fence);

void hg_npu_ppe_get_stats(struct hg_npu_ppe *p, struct hg_npu_ppe_stats *stats)
{
	if (!p || !stats) return;
	spin_lock_bh(&p->ingress_lock);
	spin_lock_bh(&p->completion_lock);
	*stats = p->stats;
	dma_rmb();
	stats->rx_live = le32_to_cpu(READ_ONCE(p->control->rx_live));
	stats->tx_live = le32_to_cpu(READ_ONCE(p->control->tx_live));
	stats->firmware_rx = le32_to_cpu(READ_ONCE(p->control->rx_count));
	stats->firmware_tx = le32_to_cpu(READ_ONCE(p->control->tx_count));
	stats->returned = le32_to_cpu(READ_ONCE(p->control->rx_return));
	stats->slow = le32_to_cpu(READ_ONCE(p->control->tx_slow));
	stats->flags = le32_to_cpu(READ_ONCE(p->control->flags));
	stats->fault = le32_to_cpu(READ_ONCE(p->control->fault));
	stats->firmware_stats_valid = false;
	for (u32 attempt = 0; attempt < 3; attempt++) {
		u32 before = le32_to_cpu(READ_ONCE(p->control->stats_sequence));
		if (before & 1) continue;
		dma_rmb();
		for (u32 band = 0; band < 2; band++) {
#define HG_READ_COUNTER(name) ((u64)le32_to_cpu(READ_ONCE(p->control->name##_low[band])) | \
	((u64)le32_to_cpu(READ_ONCE(p->control->name##_high[band])) << 32))
			stats->rx_packets[band] = HG_READ_COUNTER(rx_packets);
			stats->rx_bytes[band] = HG_READ_COUNTER(rx_bytes);
			stats->tx_packets[band] = HG_READ_COUNTER(tx_packets);
			stats->tx_bytes[band] = HG_READ_COUNTER(tx_bytes);
#undef HG_READ_COUNTER
		}
		dma_rmb();
		if (before == le32_to_cpu(READ_ONCE(p->control->stats_sequence))) { stats->firmware_stats_valid = true; break; }
	}
	stats->error = atomic_read(&p->error);
	spin_unlock_bh(&p->completion_lock);
	spin_unlock_bh(&p->ingress_lock);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_get_stats);

int hg_npu_ppe_pending(struct hg_npu_ppe *p)
{
	int ret;
	if (!p) return 0;
	spin_lock_bh(&p->ingress_lock);
	ret = atomic_read(&p->error);
	if (!ret && !p->paused) ret = hg_ppe_reclaim(p);
	if (!ret) ret = p->stats.pending;
	spin_unlock_bh(&p->ingress_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_pending);

int hg_npu_ppe_pause(struct hg_npu_ppe *p)
{
	if (!p) return -EINVAL;
	spin_lock_bh(&p->ingress_lock);
	spin_lock_bh(&p->completion_lock);
	p->accepting = false;
	p->paused = true;
	spin_unlock_bh(&p->completion_lock);
	spin_unlock_bh(&p->ingress_lock);
	cancel_delayed_work_sync(&p->reap);
	return atomic_read(&p->error);
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_pause);

int hg_npu_ppe_mark_quiesced(struct hg_npu_ppe *p)
{
	u32 i;
	if (!p || !p->paused || !p->live) return -EINVAL;
	for (i = 0; i < HG_PPE_INGRESS_COUNT; i++) {
		if (p->owned[i]) dev_kfree_skb_any(p->owned[i]);
		p->owned[i] = NULL;
	}
	p->stats.pending = 0;
	p->quiesced = true;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_mark_quiesced);

int hg_npu_ppe_free(struct hg_npu_ppe *p)
{
	u32 i;
	bool pin;
	if (!p) return 0;
	if (p->live && (!p->paused || !p->quiesced)) return -EBUSY;
	cancel_delayed_work_sync(&p->reap);
	for (i = 0; i < HG_PPE_INGRESS_COUNT; i++)
		if (p->payload[i].cpu) dma_free_coherent(p->device, HG_PPE_BUFFER_BYTES, p->payload[i].cpu, p->payload[i].dma);
	for (i = 0; i < HG_PPE_BUFFER_COUNT; i++)
		if (p->buffers[i].cpu) dma_free_coherent(p->device, HG_PPE_BUFFER_BYTES, p->buffers[i].cpu, p->buffers[i].dma);
	if (p->control) dma_free_coherent(p->device, sizeof(*p->control), p->control, p->control_dma);
	if (p->ingress) dma_free_coherent(p->device, sizeof(*p->ingress) * HG_PPE_INGRESS_COUNT, p->ingress, p->ingress_dma);
	if (p->completions) dma_free_coherent(p->device, sizeof(*p->completions) * HG_PPE_COMPLETION_COUNT, p->completions, p->completion_dma);
	if (p->stations) dma_free_coherent(p->device, sizeof(*p->stations) * HG_PPE_STATION_COUNT, p->stations, p->stations_dma);
	if (p->buffer_table) dma_free_coherent(p->device, sizeof(*p->buffer_table) * HG_PPE_BUFFER_COUNT, p->buffer_table, p->table_dma);
	pin = p->module_pin;
	kfree(p);
	if (pin) module_put(THIS_MODULE);
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_ppe_free);
