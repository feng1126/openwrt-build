// SPDX-License-Identifier: GPL-2.0-only
#include <linux/err.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include "hg_npu_route.h"

struct hg_npu_route {
	struct hg_npu_backend *backend[2];
	u32 first[2], count, next[2], epoch;
	bool active[2][1024], enabled, validated;
	spinlock_t lock;
	struct hg_npu_route_stats stats;
};

struct hg_npu_route *hg_npu_route_alloc(struct hg_npu_backend *band0,
	struct hg_npu_backend *band1, u32 first0, u32 first1, u32 count, u32 epoch)
{
	struct hg_npu_route *r;
	int ret;

	if (!band0 || !band1 || band0 == band1 || !epoch || !count || count > 1024 ||
	    first0 >= 4096 || count > 4096 - first0 ||
	    first1 < 4096 || first1 >= 8192 || count > 8192 - first1)
		return ERR_PTR(-EINVAL);
	r = kzalloc(sizeof(*r), GFP_KERNEL);
	if (!r)
		return ERR_PTR(-ENOMEM);
	if (!try_module_get(THIS_MODULE)) {
		ret = -ENODEV;
		goto fail;
	}
	ret = hg_npu_backend_pin_route(band0);
	if (ret)
		goto fail_module;
	ret = hg_npu_backend_pin_route(band1);
	if (ret) {
		hg_npu_backend_unpin_route(band0);
		goto fail_module;
	}
	r->backend[0] = band0;
	r->backend[1] = band1;
	r->first[0] = first0;
	r->first[1] = first1;
	r->count = count;
	r->epoch = epoch;
	spin_lock_init(&r->lock);
	return r;
fail_module:
	module_put(THIS_MODULE);
fail:
	kfree(r);
	return ERR_PTR(ret);
}
EXPORT_SYMBOL_GPL(hg_npu_route_alloc);

int hg_npu_route_get_range(struct hg_npu_route *r, u32 band, u32 *first, u32 *count)
{
	if (!r || band > 1 || !first || !count)
		return -EINVAL;
	*first = r->first[band];
	*count = r->count;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_route_get_range);

int hg_npu_route_activate(struct hg_npu_route *r, struct hg_npu_fw *fw)
{
	struct hg_npu_fw_status status;
	struct hg_npu_backend_state state;
	u32 i;
	int ret;

	if (!r || !fw || !fw->npu || fw->epoch != r->epoch)
		return -EINVAL;
	ret = hg_npu_fw_query(fw->npu, &status);
	if (ret)
		return ret;
	if ((status.capabilities & (HG_FW_CAP_TX | HG_FW_CAP_TX_READY)) !=
	    (HG_FW_CAP_TX | HG_FW_CAP_TX_READY))
		return -EOPNOTSUPP;
	if (status.epoch != r->epoch || !status.running || status.retired)
		return -ESTALE;
	for (i = 0; i < 2; i++) {
		hg_npu_backend_get_state(r->backend[i], &state);
		if (!state.running || state.paused || state.quiesced || state.io_error)
			return -ESHUTDOWN;
	}
	spin_lock_bh(&r->lock);
	ret = r->enabled ? -EALREADY : 0;
	if (!ret) {
		r->enabled = true;
		r->validated = true;
	}
	spin_unlock_bh(&r->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_route_activate);

void hg_npu_route_deactivate(struct hg_npu_route *r)
{
	spin_lock_bh(&r->lock);
	r->enabled = false;
	spin_unlock_bh(&r->lock);
}
EXPORT_SYMBOL_GPL(hg_npu_route_deactivate);

int hg_npu_route_resume(struct hg_npu_route *r)
{
	struct hg_npu_backend_state s;
	u32 i;
	int ret = 0;

	spin_lock_bh(&r->lock);
	if (!r->validated) {
		ret = -ESHUTDOWN;
		goto out;
	}
	for (i = 0; i < 2; i++) {
		hg_npu_backend_get_state(r->backend[i], &s);
		if (!s.running || s.paused || s.quiesced || s.io_error) {
			ret = -ESHUTDOWN;
			goto out;
		}
	}
	r->enabled = true;
out:
	spin_unlock_bh(&r->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_route_resume);

int hg_npu_route_handle(struct hg_npu_route *r, u32 token)
{
	u32 band;
	int ret = 0;

	if (!r)
		return 0;
	spin_lock_bh(&r->lock);
	for (band = 0; band < 2; band++) {
		if (token < r->first[band] || token - r->first[band] >= r->count)
			continue;
		if (hg_npu_backend_tx_done(r->backend[band], token))
			r->stats.rejected++;
		else
			r->stats.completed++;
		/* A reserved token always stays out of the software free path. */
		ret = 1;
		break;
	}
	spin_unlock_bh(&r->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_route_handle);

int hg_npu_route_submit(struct hg_npu_route *r, u32 band, struct sk_buff *skb,
	const void *metadata, u32 length)
{
	u8 copy[HG_NPU_TX_MT7916_META_LEN];
	u32 i, index, token;
	int ret = -ENOSPC;

	if (!r || band > 1 || !skb || !metadata || length != sizeof(copy))
		return -EINVAL;
	memcpy(copy, metadata, sizeof(copy));
	spin_lock_bh(&r->lock);
	if (!r->enabled) {
		ret = -ESHUTDOWN;
		goto out;
	}
	for (i = 0; i < r->count; i++) {
		index = r->next[band];
		r->next[band] = (index + 1) % r->count;
		token = r->first[band] + index;
		if (r->active[band][index] &&
		    hg_npu_backend_token_pending(r->backend[band], token))
			continue;
		r->active[band][index] = false;
		copy[HG_NPU_TX_TOKEN_OFFSET] = token;
		copy[HG_NPU_TX_TOKEN_OFFSET + 1] = token >> 8;
		ret = hg_npu_backend_submit(r->backend[band], skb, copy, sizeof(copy));
		if (!ret) {
			r->active[band][index] = true;
			r->stats.submitted++;
		}
		goto out;
	}
	r->stats.full++;
out:
	spin_unlock_bh(&r->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_route_submit);

void hg_npu_route_get_stats(struct hg_npu_route *r, struct hg_npu_route_stats *stats)
{
	spin_lock_bh(&r->lock);
	*stats = r->stats;
	spin_unlock_bh(&r->lock);
}
EXPORT_SYMBOL_GPL(hg_npu_route_get_stats);

int hg_npu_route_free(struct hg_npu_route *r)
{
	struct hg_npu_backend_state s;
	u32 i;

	if (!r)
		return 0;
	if (r->enabled)
		return -EBUSY;
	for (i = 0; i < 2; i++) {
		hg_npu_backend_get_state(r->backend[i], &s);
		if (s.armed && (!s.paused || !s.quiesced))
			return -EBUSY;
	}
	for (i = 0; i < 2; i++)
		hg_npu_backend_unpin_route(r->backend[i]);
	kfree(r);
	module_put(THIS_MODULE);
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_route_free);
