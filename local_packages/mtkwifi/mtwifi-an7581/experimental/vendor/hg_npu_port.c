/* SPDX-License-Identifier: GPL-2.0-only */
/* MT7916 vendor-side ownership and lifecycle glue for the HG NPU ABI. */
#include "rt_config.h"
#include "hg_npu_vendor.h"
#include "hg_airoha/hg_npu_route.h"
#include "hg_airoha/hg_npu_wfdma.h"
#include "hg_airoha_rx_bridge.h"

#ifdef HG_AIROHA_NPU_BACKEND
static void hg_token_queues_lock(PKT_TOKEN_CB *cb)
{
	RTMP_SEM_LOCK(&cb->que[0].enq_lock);
	RTMP_SEM_LOCK(&cb->que[0].deq_lock);
	RTMP_SEM_LOCK(&cb->que[1].enq_lock);
	RTMP_SEM_LOCK(&cb->que[1].deq_lock);
}

static void hg_token_queues_unlock(PKT_TOKEN_CB *cb)
{
	RTMP_SEM_UNLOCK(&cb->que[1].deq_lock);
	RTMP_SEM_UNLOCK(&cb->que[1].enq_lock);
	RTMP_SEM_UNLOCK(&cb->que[0].deq_lock);
	RTMP_SEM_UNLOCK(&cb->que[0].enq_lock);
}

int hg_mtwifi_npu_bind_tx_route(void *adapter, struct hg_npu_route *route)
{
	RTMP_ADAPTER *ad = adapter;
	PKT_TOKEN_CB *cb;
	RTMP_CHIP_CAP *cap;
	u32 first[2], count[2], i;
	int ret = -EBUSY;

	if (!ad || !route || RTMP_TEST_FLAG(ad, fRTMP_ADAPTER_START_UP) ||
	    rcu_access_pointer(ad->hg_npu_route))
		return -EINVAL;
	cb = hc_get_ct_cb(ad->hdev_ctrl);
	cap = hc_get_chip_cap(ad->hdev_ctrl);
	if (!cb || cb->que_nums != 2 || !cap->multi_token_ques_per_band ||
	    cap->tkn_info.band0_token_cnt != 4096 || cap->tkn_info.hw_tx_token_cnt != 8192)
		return -EOPNOTSUPP;
	for (i = 0; i < 2; i++) {
		if (hg_npu_route_get_range(route, i, &first[i], &count[i]))
			return -EINVAL;
	}
	hg_token_queues_lock(cb);
	/* Only an untouched queue can be repartitioned. No driver token record
	 * is moved into the NPU, and the NPU never owns a software skb record. */
	for (i = 0; i < 2; i++) {
		struct token_tx_pkt_queue *q = &cb->que[i];

		if (!q->token_inited || !q->free_id || !q->pkt_token || q->total_enq_cnt ||
		    atomic_read(&q->free_token_cnt) != q->pkt_tkid_cnt ||
		    first[i] <= q->pkt_tkid_start || first[i] > q->pkt_tkid_end ||
		    count[i] > q->pkt_tkid_end - first[i] + 1)
			goto out;
	}
	for (i = 0; i < 2; i++) {
		struct token_tx_pkt_queue *q = &cb->que[i];

		ad->hg_npu_sw_end[i] = q->pkt_tkid_end;
		ad->hg_npu_sw_count[i] = q->pkt_tkid_cnt;
		ad->hg_npu_sw_array[i] = q->pkt_tkid_aray;
		ad->hg_npu_sw_high[i] = q->high_water_mark_per_band[i];
		q->pkt_tkid_end = first[i] - 1;
		q->pkt_tkid_cnt = first[i] - q->pkt_tkid_start;
		q->pkt_tkid_aray = q->pkt_tkid_cnt + 1;
		q->id_head = 0;
		q->id_tail = q->pkt_tkid_cnt;
		q->free_id[q->pkt_tkid_cnt] = q->pkt_tkid_invalid;
		q->high_water_mark_per_band[i] = q->pkt_tkid_cnt;
		atomic_set(&q->free_token_cnt, q->pkt_tkid_cnt);
	}
	ret = 0;
out:
	hg_token_queues_unlock(cb);
	if (!ret)
		rcu_assign_pointer(ad->hg_npu_route, route);
	return ret;
}

int hg_mtwifi_npu_unbind_tx_route(void *adapter, struct hg_npu_route *route)
{
	RTMP_ADAPTER *ad = adapter;
	PKT_TOKEN_CB *cb;
	u32 i, j;
	int ret = 0;

	if (!ad || !route || rcu_access_pointer(ad->hg_npu_route) != route ||
	    (RTMP_TEST_FLAG(ad, fRTMP_ADAPTER_START_UP) &&
	     !RTMP_TEST_FLAG(ad, fRTMP_ADAPTER_HALT_IN_PROGRESS)))
		return -EINVAL;
	cb = hc_get_ct_cb(ad->hdev_ctrl);
	if (!cb || cb->que_nums != 2)
		return -EINVAL;
	/* Caller has stopped producers, drained NPU TX-free and synchronized
	 * vendor IRQ/tasklet delivery. Retain the route if software TX is busy. */
	hg_token_queues_lock(cb);
	for (i = 0; i < 2; i++)
		if (atomic_read(&cb->que[i].free_token_cnt) != cb->que[i].pkt_tkid_cnt)
			ret = -EBUSY;
	hg_token_queues_unlock(cb);
	if (ret)
		return ret;
	rcu_assign_pointer(ad->hg_npu_route, NULL);
	synchronize_rcu();
	hg_token_queues_lock(cb);
	for (i = 0; i < 2; i++) {
		struct token_tx_pkt_queue *q = &cb->que[i];

		q->pkt_tkid_end = ad->hg_npu_sw_end[i];
		q->pkt_tkid_cnt = ad->hg_npu_sw_count[i];
		q->pkt_tkid_aray = ad->hg_npu_sw_array[i];
		q->high_water_mark_per_band[i] = ad->hg_npu_sw_high[i];
		q->id_head = 0;
		q->id_tail = q->pkt_tkid_cnt;
		for (j = 0; j < q->pkt_tkid_cnt; j++)
			q->free_id[j] = q->pkt_tkid_start + j;
		q->free_id[q->pkt_tkid_cnt] = q->pkt_tkid_invalid;
		atomic_set(&q->free_token_cnt, q->pkt_tkid_cnt);
	}
	hg_token_queues_unlock(cb);
	return 0;
}

int hg_mtwifi_npu_route_tx_complete(void *adapter, unsigned int token)
{
	RTMP_ADAPTER *ad = adapter;
	struct hg_npu_route *route;
	int owned;

	rcu_read_lock();
	route = rcu_dereference(ad->hg_npu_route);
	owned = route ? hg_mtwifi_npu_ppe_tx_done(ad, token) : 0;
	if (!owned) owned = hg_npu_route_handle(route, token);
	rcu_read_unlock();
	return owned;
}
#endif
