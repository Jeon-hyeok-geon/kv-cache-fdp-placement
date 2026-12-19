"""kvlink_check.py 자체 점검. 사용: python test_kvlink_check.py (노트북, 서버 불필요)

가짜 기록 폴더: chunk 3개 생성(그중 key -a1은 지워졌다가 다시 생김), 요청 2개가 같은 prefix를 동시에 저장.
"""
import json
import os
import tempfile

import kvlink_check as kc


def make_run(d, extra_done=False):
    os.makedirs(os.path.join(d, "proxy"))
    log = ["INFO KVLINK t=1.0 req=chatcmpl-kvp1-aaaa1111 key=-a1 event=disk_done",
           "INFO KVLINK t=1.1 req=chatcmpl-kvp2-bbbb2222 key=-a1 event=skip_inflight",   # 같은 prefix, 먼저 쓰는 중
           "INFO KVLINK t=1.2 req=chatcmpl-kvp2-bbbb2222 key=b2 event=disk_done",
           "INFO KVLINK t=5.0 req=chatcmpl-kvp2-bbbb2222 key=-a1 event=skip_exists",
           "INFO KVLINK t=9.0 req=chatcmpl-kvp1-aaaa1111 key=-a1 event=disk_done",       # 지워진 뒤 다시 씀
           "INFO [req_id=x] Stored 256 out of total 512 tokens"]
    if extra_done:
        log.append("INFO KVLINK t=9.5 req=chatcmpl-kvp1-aaaa1111 key=b2 event=disk_done")
    open(os.path.join(d, "vllm.log"), "w", encoding="utf-8").write("\n".join(log) + "\n")
    name = lambda k: f"Qwen-Qwen3-1.7B@1@0@{k}@bfloat16.pt"
    rows = ["t_wall,event,name", f"1.0,CREATE,{name('-a1')}", f"1.2,CREATE,{name('b2')}",
            f"8.0,DELETE,{name('-a1')}", f"9.0,CREATE,{name('-a1')}"]
    open(os.path.join(d, "ino.csv"), "w", encoding="utf-8").write("\n".join(rows) + "\n")
    proxy = [{"seq": 1, "headers": {"x-session-id": "ses_main"}},
             {"seq": 2, "headers": {"x-session-id": "ses_sub", "x-parent-session-id": "ses_main"}}]
    open(os.path.join(d, "proxy", "index.jsonl"), "w", encoding="utf-8").write("\n".join(map(json.dumps, proxy)) + "\n")


with tempfile.TemporaryDirectory() as d:
    make_run(d)
    r = kc.check(*kc.load(d))
    assert r["chunk 파일 생성"] == 3 and r["disk_done"] == 3, r
    assert r["key별 생성 수와 disk_done 수가 다른 key"] == 0, r
    assert r["proxy 기록에 이어진 disk_done"] == 3, r
    assert r["sub-agent 요청 / 전체 요청"] == "1 / 2 (50.0%)" and r["sub-agent가 쓴 chunk / 전체 disk_done"] == "1 / 3 (33.3%)", r
    assert r["skip_exists"] == 1 and r["skip_inflight"] == 1 and r["안 이어진 요청 ID 예"] == [], r
with tempfile.TemporaryDirectory() as d:
    make_run(d, extra_done=True)                           # 파일 없이 disk_done만 하나 더 → 중복 집계로 잡혀야 한다
    assert kc.check(*kc.load(d))["key별 생성 수와 disk_done 수가 다른 key"] == 1
print("통과")
