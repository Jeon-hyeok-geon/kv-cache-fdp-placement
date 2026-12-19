"""chunk마다 LifeKV식 KV 역할(shared-prefix · prior-turn · active)을 붙인다. Server Hint-1 라벨러가 이 역할을 class로 쓴다.
목적: 서버(runtime)가 요청 본문만 보고 아는 KV 역할로 chunk를 나눈다. LifeKV(IISWC 2026)의 역할 분류를 우리 쓰기 경로에 맞췄다.
기능: 요청마다 Qwen3 chat template으로 token 경계 두 개를 잰다.
      S = system prompt + tool 정의까지의 token 수: 여러 세션이 같이 쓰는 앞부분
      B = 마지막 assistant 메시지까지의 token 수: 이전 턴 · 이전 단계의 기록
      chunk [pos×256, pos×256+256)의 끝이 S 이하면 shared-prefix, 시작이 B 이상이면 active(이번에 새로 들어온 메시지), 나머지는 prior-turn.
      LifeKV의 retained-context(쉬는 대화를 남겨 둔 KV)는 쓰는 순간에 정해지지 않아 쓰지 않는다. LMCache는 prefill 때 바로 쓴다.
      화면 확인: template으로 잰 prompt 길이와 vLLM이 잰 길이(tokens 열)의 차이, 역할별 chunk 수와 수명.
사용: python role_info.py <기록 폴더> <chunks-info.csv> <out.csv>   (out = chunks-info 열 + role · S · B)
"""
import csv, json, math, os, sys
from multiprocessing import Pool

os.environ.setdefault("HF_HOME", "/mnt/nvme/kv-ssd/cache/huggingface")
os.environ["HF_HUB_OFFLINE"] = "1"
CHUNK = 256
TOK = None


def init():
    global TOK
    from transformers import AutoTokenizer
    TOK = AutoTokenizer.from_pretrained("Qwen/Qwen3-1.7B")


def n(msgs, tools, gen=False):
    text = TOK.apply_chat_template(msgs, tools=tools or None, tokenize=False, add_generation_prompt=gen)
    return len(TOK(text, add_special_tokens=False)["input_ids"])


def bounds(job):
    seq, path = job
    d = json.load(open(path, encoding="utf-8"))
    m, tools = d["messages"], d.get("tools")
    S = n(m[:1], tools) if m and m[0]["role"] == "system" else 0
    la = max([i for i, x in enumerate(m) if x["role"] == "assistant"], default=-1)
    B = n(m[:la + 1], tools) if la >= 0 else S
    return seq, S, B, n(m, tools, gen=True)


def role(pos, S, B):
    a = pos * CHUNK
    return "shared-prefix" if a + CHUNK <= S else "active" if a >= B else "prior-turn"


if __name__ == "__main__":
    run, info, out = sys.argv[1:4]
    rows = list(csv.DictReader(open(info, encoding="utf-8")))
    body = {}
    for line in open(os.path.join(run, "proxy", "index.jsonl"), encoding="utf-8"):
        p = json.loads(line)
        body[str(p["seq"])] = os.path.join(run, "proxy", p["body_file"])
    seqs = sorted({r["seq"] for r in rows if r["seq"]}, key=int)
    with Pool(48, initializer=init) as pool:
        b = {s: (S, B, full) for s, S, B, full in pool.imap_unordered(bounds, [(s, body[s]) for s in seqs], chunksize=16)}

    diff = [abs(b[s][2] - int(r["tokens"])) / int(r["tokens"]) for s, r in {r["seq"]: r for r in rows if r["seq"]}.items()]
    print(f"요청 {len(seqs)}개: template 길이와 vLLM 길이 차이 평균 {100 * sum(diff) / len(diff):.2f}%, 1% 이내 {100 * sum(x <= 0.01 for x in diff) / len(diff):.0f}%")
    for r in rows:
        S, B, _ = b.get(r["seq"], (0, 0, 0))
        r["role"], r["S"], r["B"] = (role(int(r["pos"]), S, B), S, B) if r["seq"] else ("", "", "")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    by = {}
    for r in rows:
        life = float(r["t_delete"]) - float(r["t_create"]) if r["t_delete"] else math.inf
        by.setdefault(r["role"], []).append(life)
    for k, v in sorted(by.items()):
        fin = sorted(x for x in v if x < math.inf)
        q = lambda f: f"{fin[min(len(fin) - 1, int(f * len(fin)))] / 60:.0f}" if fin else "-"
        print(f"  {k or '(요청 없음)'}: chunk {len(v)}개, 수명(분) p10 {q(.1)} · p50 {q(.5)} · p90 {q(.9)}, 끝까지 남음 {100 * (len(v) - len(fin)) / len(v):.0f}%")
