"""Execute real route/RX/TX/backend implementations against the Linux model."""
from pathlib import Path
import ast
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'
# Reuse Linux primitives only; do not execute the other test or reuse its main.
tree = ast.parse((root / 'tests/test-mtwifi-npu-backend.py').read_text())
stub = next(ast.literal_eval(node.value) for node in tree.body
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'stub'
                                                   for t in node.targets))
query = r'''
#include "hg_npu_fw.h"
static struct hg_npu_fw_status firmware_status={HG_FW_MAGIC,HG_FW_ABI,3,1,1,0,0,3};
int hg_npu_fw_query(struct airoha_npu *npu,struct hg_npu_fw_status *s) {
 assert(npu);*s=firmware_status;return 0;
}
'''
harness = r'''
static void receive_unused(void *p,struct sk_buff *s,u32 i,u32 d) {
 (void)p;(void)i;(void)d;release(s);
}
int main(void) {
 struct device device={0};struct regmap map={0};
 struct hg_npu_backend_callbacks cb={receive_unused};
 struct hg_npu_backend *b[2];
 for(unsigned i=0;i<2;i++) {
  b[i]=hg_npu_backend_alloc(&device,&map,19+i,i,&cb,NULL);assert(!IS_ERR(b[i]));
 }
 assert(IS_ERR(hg_npu_route_alloc(b[0],b[1],4095,7168,2,1)));
 assert(IS_ERR(hg_npu_route_alloc(b[0],b[1],3072,8192,2,1)));
 assert(IS_ERR(hg_npu_route_alloc(b[0],b[0],3072,7168,2,1)));
 struct hg_npu_route *r=hg_npu_route_alloc(b[0],b[1],3072,7168,2,1);
 assert(!IS_ERR(r)&&b[0]->route_refs==1&&b[1]->route_refs==1);
 assert(hg_npu_backend_free(b[0])==-EBUSY);
 struct hg_npu_fw fw={&provider,1};
 assert(hg_npu_route_activate(r,&fw)==-EOPNOTSUPP); /* RX-only firmware. */
 firmware_status.capabilities|=HG_FW_CAP_TX|HG_FW_CAP_TX_READY;
 assert(hg_npu_route_activate(r,&fw)==-ESHUTDOWN);
 for(unsigned i=0;i<2;i++) {
  assert(!hg_npu_backend_arm(b[i])&&!hg_npu_backend_run(b[i]));
  assert(!hg_npu_backend_poll(&b[i]->napi,64));
 }
 assert(!hg_npu_route_activate(r,&fw));
 assert(hg_npu_route_activate(r,&fw)==-EALREADY);
 assert(!hg_npu_route_handle(r,3)&&!hg_npu_route_handle(r,4096));
 assert(hg_npu_route_handle(r,3072)==1); /* Unknown reserved token is consumed. */
 u8 meta[76]={0};meta[34]=0xaa;meta[35]=0x55;
 struct sk_buff *a=packet(64),*c=packet(64),*d=packet(64);unsigned aid=a->id,cid=c->id,did=d->id;
 assert(!hg_npu_route_submit(r,0,a,meta,sizeof(meta)));
 assert(!hg_npu_route_submit(r,0,c,meta,sizeof(meta)));
 assert(meta[34]==0xaa&&meta[35]==0x55);
 assert(b[0]->tx->slots[0].token==3072&&b[0]->tx->slots[1].token==3073);
 assert(hg_npu_route_submit(r,0,d,meta,sizeof(meta))==-ENOSPC&&!freed[did]);
 assert(hg_npu_route_handle(r,3072)==1&&!freed[aid]);
 assert(hg_npu_route_handle(r,3072)==1); /* Duplicate cannot fall through. */
 assert(hg_npu_route_submit(r,0,d,meta,sizeof(meta))==-ENOSPC); /* Host not done. */
 assert(hg_npu_tx_complete(b[0]->tx,2,64)==2&&freed[aid]&&!freed[cid]);
 assert(!hg_npu_route_submit(r,0,d,meta,sizeof(meta)));
 assert(b[0]->tx->slots[2].token==3072); /* Both completions permit reuse. */
 struct sk_buff *e=packet(64);unsigned eid=e->id;
 assert(!hg_npu_route_submit(r,1,e,meta,sizeof(meta)));
 assert(b[1]->tx->slots[0].token==7168);
 assert(hg_npu_route_handle(r,7168)==1&&!freed[eid]);
 assert(hg_npu_tx_complete(b[1]->tx,1,64)==1&&freed[eid]);
 hg_npu_route_deactivate(r);
 e=packet(64);assert(hg_npu_route_submit(r,1,e,meta,sizeof(meta))==-ESHUTDOWN);release(e);
 assert(hg_npu_route_handle(r,3073)==1&&freed[cid]);
 assert(hg_npu_route_free(r)==-EBUSY); /* Hardware queues still armed. */
 for(unsigned i=0;i<2;i++) {
  assert(!hg_npu_backend_pause(b[i]));
  assert(!hg_npu_backend_mark_quiesced(b[i])); /* Test assertion, not hardware proof. */
 }
 assert(freed[did]);
 assert(!hg_npu_route_free(r)&&!b[0]->route_refs&&!b[1]->route_refs);
 for(unsigned i=0;i<2;i++)assert(!hg_npu_backend_free(b[i]));
 assert(!allocations&&!module_refs&&!device.refs&&!irq_count);
 for(unsigned i=1;i<=skb_ids;i++)assert(freed[i]==1);
 puts("PASS: real per-band token routing, software/reserved classification, no ENOENT fallback, duplicate rejection, dual-completion ID reuse, firmware TX capability gate, private metadata, shutdown and backend lifetime pins");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-route-') as directory:
    tmp = Path(directory)
    for header in source.glob('*.h'):
        (tmp / header.name).write_text('\n'.join(line for line in header.read_text().splitlines()
                                                if not line.startswith('#include <linux/')))
    code = stub + query
    for name in ['hg_npu_rx.c', 'hg_npu_tx.c', 'hg_npu_backend.c', 'hg_npu_route.c']:
        code += '\n' + '\n'.join(line for line in (source / name).read_text().splitlines()
                                 if not line.startswith('#include <linux/'))
    (tmp / 'test.c').write_text(code + harness)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-function', '-Wno-misleading-indentation',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    str(tmp / 'test.c'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True,
                   env={**os.environ, 'UBSAN_OPTIONS': 'halt_on_error=1'})
