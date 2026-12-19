"""1단계 점검: 디스크에 생긴 chunk 파일이 어느 요청에서 왔는지 이어지는지 본다.

목적: LMCache KVLINK 패치(kvlink.patch)와 proxy의 X-Request-Id(kvp<seq>)가 제대로 동작하는지 확인한다.
사용: python kvlink_check.py <기록 폴더>
      기록 폴더에는 vllm.log, ino.csv, proxy/index.jsonl(또는 index.jsonl)이 있어야 한다.
보는 것:
  1) chunk 파일 생성(ino.csv CREATE)과 KVLINK disk_done이 key마다 같은 수인가 (중복 집계 · 빠짐 없음)
  2) disk_done의 요청 ID가 proxy 기록(seq)에 이어지는가
  3) sub-agent 요청 비율(proxy)과 sub-agent가 쓴 chunk 비율(disk_done). sub-agent = x-parent-session-id가 있는 요청
  4) skip_exists · skip_inflight 수 (이미 있거나 다른 요청이 쓰는 중이라 건너뛴 chunk)
"""
import collections
import csv
import json
import os
import re
import sys

LINE = re.compile(r"KVLINK t=(\S+) req=(\S+) key=(\S+) event=(\w+)")
REQ = re.compile(r"chatcmpl-kvp(\d+)-")   # vLLM 요청 ID = chatcmpl-<X-Request-Id>-<무작위 8자>


def load(run):
    with open(os.path.join(run, "vllm.log"), encoding="utf-8", errors="ignore") as f:
        ev = [m.groups() for m in map(LINE.search, f) if m]
    with open(os.path.join(run, "ino.csv"), encoding="utf-8") as f:
        created = [r["name"].split("@")[3] for r in csv.DictReader(f) if r["event"] == "CREATE"]   # 파일 이름의 4번째 칸 = chunk key
    idx = os.path.join(run, "proxy", "index.jsonl")
    idx = idx if os.path.exists(idx) else os.path.join(run, "index.jsonl")
    with open(idx, encoding="utf-8") as f:
        proxy = {int(p["seq"]): p for p in map(json.loads, f)}
    return ev, created, proxy


def check(ev, created, proxy):
    done = [(req, key) for _, req, key, e in ev if e == "disk_done"]
    by_key_file, by_key_done = collections.Counter(created), collections.Counter(k for _, k in done)
    is_sub = lambda p: "x-parent-session-id" in {h.lower() for h in p.get("headers", {})}
    linked = [proxy.get(int(m.group(1))) if (m := REQ.match(req)) else None for req, _ in done]
    sub = [p for p in linked if p and is_sub(p)]
    n_sub_req = sum(map(is_sub, proxy.values()))
    pct = lambda a, b: f"{a} / {b} ({100 * a / b:.1f}%)" if b else f"{a} / 0"
    return {
        "chunk 파일 생성": len(created),
        "disk_done": len(done),
        "key별 생성 수와 disk_done 수가 다른 key": sum(1 for k in by_key_file.keys() | by_key_done.keys()
                                                if by_key_file[k] != by_key_done[k]),
        "proxy 기록에 이어진 disk_done": sum(p is not None for p in linked),
        "sub-agent 요청 / 전체 요청": pct(n_sub_req, len(proxy)),
        "sub-agent가 쓴 chunk / 전체 disk_done": pct(len(sub), len(done)),
        "skip_exists": sum(e == "skip_exists" for *_, e in ev),
        "skip_inflight": sum(e == "skip_inflight" for *_, e in ev),
        "안 이어진 요청 ID 예": [req for (req, _), p in zip(done, linked) if p is None][:3],
    }


if __name__ == "__main__":
    for k, v in check(*load(sys.argv[1])).items():
        print(f"{k}: {v}")
