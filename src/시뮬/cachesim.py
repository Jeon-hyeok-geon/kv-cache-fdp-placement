"""cache 시뮬레이터: 기록의 쓰기는 그대로 두고, 퇴출 정책만 바꿔 chunk 삭제 시각을 다시 만든다.
목적: 선행 연구의 퇴출 정책마다 No hint · Oracle WAF를 비교한다(gcsim 입력 chunk 표를 만든다).
기능: 1) 요청 r(세션 S, prompt P token)은 S가 쓴 chunk 중 위치 pos < P/256인 것을 건드린다(LMCache lookup = 접근).
      2) 세션 끝 = 그 세션의 마지막 요청이 끝난 시각(t_done).
      3) cache 용량 = 원래 기록에서 동시에 살아 있던 최대 chunk 수. 넘치면 정책대로 하나씩 지운다.
      shortcut: 퇴출이 바뀌어 생기는 추가 miss · 재쓰기는 넣지 않는다(쓰기는 기록 그대로). 정밀 비교가 필요하면 GPU 재기록.
사용: python cachesim.py <기록 폴더> <chunks-info.csv> <정책> <out.csv>
정책: lru fifo lfu mru random kvt-mru kvt-lru end-sub end-all ttl<초> hb90 rr rr-cs
      rr: RR-Evict(arXiv 2609.32278 §3.2). 요청이 없는(idle) 세션을 돌아가며 각 세션의 끝 chunk(pos 최대)를 하나씩 지운다.
      rr-cs: rr + completion signal. 끝난 세션의 chunk를 먼저 지운다
"""
import collections, csv, heapq, json, math, os, random, sys

run, info, pol, out = sys.argv[1:5]
CHUNK_TOKENS = 256

ses, t_req, t_end, t_done, ptok, is_sub = {}, {}, {}, collections.defaultdict(float), {}, {}
for line in open(os.path.join(run, "proxy", "index.jsonl"), encoding="utf-8"):
    p = json.loads(line)
    h = {k.lower(): v for k, v in p["headers"].items()}
    s, q = h.get("x-session-id", ""), int(p["seq"])
    ses[q], t_req[q] = s, p["t_request"]
    t_end[q] = p.get("t_done") or p["t_request"]
    t_done[s] = max(t_done[s], p.get("t_done") or p["t_request"])
    ptok[q] = ((p.get("response") or {}).get("usage") or {}).get("prompt_tokens") or 0
    is_sub[s] = bool(h.get("x-parent-session-id"))

rows = [r for r in csv.DictReader(open(info, encoding="utf-8")) if r["t_create"]]
tc = [float(r["t_create"]) for r in rows]
old = [float(r["t_delete"]) if r["t_delete"] else math.inf for r in rows]
cses = [ses.get(int(r["seq"]), "") if r["seq"] else "" for r in rows]
cpos = [int(r["pos"]) if r["pos"] else -1 for r in rows]

live = cap = 0
for _, x in sorted([(a, 1) for a in tc] + [(b, -1) for b in old if b < math.inf]):
    live += x
    cap = max(cap, live)
if pol == "hb90":
    cap = int(cap * 0.9)

# 사건: (시각, 종류, 값). 종류 0 = 세션 끝, 1 = 요청(접근), 2 = chunk 쓰기, 3 = 요청 끝
ev = [(t_done[s], 0, s) for s in t_done]
ev += [(t_end[q], 3, q) for q in t_end]
ev += [(t_req[q], 1, q) for q in t_req]
ev += [(t, 2, i) for i, t in enumerate(tc)]
ev.sort()

alive = collections.OrderedDict()   # 접근 순서(LRU 순서). 값 = 마지막 접근 시각
ins = {}                            # 쓰기 순서(FIFO)
cnt = collections.Counter()         # 접근 횟수(LFU)
lfu = []                            # (횟수, 쓰기 순서, id)
expired = collections.OrderedDict() # KVTether: 끝난 context의 chunk, 끝난 순서
by_ses = collections.defaultdict(set)
chain = collections.defaultdict(dict)  # 세션 -> pos -> 최근 chunk
rnd, rlist, rpos = random.Random(0), [], {}
td = {}
ins_order = collections.OrderedDict()  # FIFO 순서
TTL = int(pol[3:]) if pol.startswith("ttl") else None
rrq, inq, inflight = collections.deque(), set(), collections.Counter()  # RR-Evict: 세션 순번, 처리 중인 요청 수


def drop(i, t):
    td[i] = max(t, tc[i] + 1e-6)
    alive.pop(i, None); expired.pop(i, None); ins_order.pop(i, None)
    by_ses[cses[i]].discard(i)
    if pol == "random":
        j = rpos.pop(i); last = rlist.pop()
        if last != i:
            rlist[j] = last; rpos[last] = j


def victim():
    if (pol.startswith("kvt") or pol == "rr-cs") and expired:
        return next(iter(expired))
    if pol.startswith("rr"):
        for _ in range(len(rrq)):
            s = rrq.popleft()
            mine = [i for i in by_ses[s] if i in alive]
            if not mine:
                inq.discard(s)
                continue
            rrq.append(s)
            if inflight[s] == 0:
                return max(mine, key=cpos.__getitem__)
        return next(iter(alive))   # idle 세션이 없으면 LRU
    if pol in ("lru", "end-sub", "end-all", "hb90") or TTL or pol == "kvt-lru":
        return next(iter(alive))
    if pol in ("mru", "kvt-mru"):
        return next(reversed(alive))
    if pol == "fifo":
        return next(iter(ins_order))
    if pol == "lfu":
        while True:
            c, k, i = heapq.heappop(lfu)
            if i in alive and cnt[i] == c:
                return i
    if pol == "random":
        return rlist[rnd.randrange(len(rlist))]
    raise SystemExit(f"정책 모름: {pol}")



def touch(i, t):
    if i in expired or i not in alive:
        return
    alive.move_to_end(i); alive[i] = t
    cnt[i] += 1
    if pol == "lfu":
        heapq.heappush(lfu, (cnt[i], ins[i], i))


for t, kind, v in ev:
    if TTL:   # 마지막 접근 뒤 TTL이 지난 chunk를 그 시각에 지운다
        while alive:
            i = next(iter(alive))
            if alive[i] + TTL > t:
                break
            drop(i, alive[i] + TTL)
    if kind == 0:
        if pol.startswith("kvt") or pol == "rr-cs":
            for i in list(by_ses[v]):
                alive.pop(i, None); expired[i] = t
        elif pol == "end-all" or (pol == "end-sub" and is_sub.get(v)):
            for i in list(by_ses[v]):
                drop(i, t)
    elif kind == 3:
        inflight[ses[v]] -= 1
    elif kind == 1:
        s, n = ses[v], ptok[v] // CHUNK_TOKENS
        inflight[s] += 1
        for p, i in list(chain[s].items()):
            if p < n:
                touch(i, t)
    else:
        i = v
        while len(alive) + len(expired) >= cap:
            x = victim()
            drop(x, t)
        alive[i] = t; ins[i] = len(ins); ins_order[i] = None
        cnt[i] = 1
        if cses[i] not in inq:
            rrq.append(cses[i]); inq.add(cses[i])
        by_ses[cses[i]].add(i)
        if pol == "lfu":
            heapq.heappush(lfu, (1, ins[i], i))
        if pol == "random":
            rpos[i] = len(rlist); rlist.append(i)
        if cses[i] and cpos[i] >= 0:
            chain[cses[i]][cpos[i]] = i

with open(out, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    for i, r in enumerate(rows):
        r["t_delete"] = f"{td[i]:.6f}" if i in td else ""
        w.writerow(r)

both = [(old[i], td[i]) for i in td if old[i] < math.inf]
mad = sum(abs(a - b) for a, b in both) / len(both) / 60 if both else 0
print(f"{pol}: cache {cap} chunk, 지움 {len(td)} (원래 {sum(o < math.inf for o in old)}), "
      f"둘 다 지운 chunk {len(both)}개의 삭제 시각 차이 평균 {mad:.1f}분")
