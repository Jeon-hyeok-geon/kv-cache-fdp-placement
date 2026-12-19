"""chunk 정보 표: 기록 폴더에서 chunk 수명마다 그 chunk를 쓴 요청의 정보를 붙인다. hint_label.py의 입력이다.
목적: Server Hint · Agent Hint 라벨러가 chunk마다 "쓰는 시점에 알 수 있는 정보"를 읽게 한다.
기능: ino.csv의 CREATE · DELETE로 수명 행을 만들고(ino_to_chunks.convert, 이름 규칙 같음), 같은 key의 n번째 CREATE를
      LMCache KVLINK의 n번째 disk_done과 잇는다. disk_done의 요청 ID(chatcmpl-kvp<seq>-)는 proxy 기록의 seq와 같다.
      요청마다: prompt 길이 · LMCache hit token(vllm.log "Reqid" 줄), x-session-id, x-parent-session-id(있으면 sub-agent).
      sub-agent 세션마다: 부모 턴 기록(s*/turn-*.jsonl)의 task 호출 metadata.sessionId → subagent_type.
      chunk의 prompt 안 위치(chunk 번호) pos = hit token ÷ 256 + 그 요청의 disk_done 중 몇 번째인가(0부터).
열: name · t_create · t_delete(make_trace.py 입력과 같다) + seq · tokens · hit · pos · sub(1 = sub-agent) · sub_type(main agent는 main)
    요청과 안 이어진 chunk(멈출 때 쓰던 것 등)는 seq부터 빈칸이다.
사용: python chunk_info.py <기록 폴더> chunks-info.csv   (서버에서 돌린다. vllm.log와 proxy 폴더가 크다)
"""
import collections, csv, glob, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ino_to_chunks import convert

DONE = re.compile(r"KVLINK t=\S+ req=chatcmpl-kvp(\d+)-\S+ key=(\S+) event=disk_done")
REQ = re.compile(r"Reqid: chatcmpl-kvp(\d+)-\S+, Total tokens (\d+),.*LMCache hit tokens: (\d+)")
CHUNK_TOKENS = 256
COLS = ["name", "t_create", "t_delete", "seq", "tokens", "hit", "pos", "sub", "sub_type"]


def sub_types(run):
    """sub-agent 세션 ID → subagent_type. 띄우기에 실패한 task 호출은 세션 ID가 없어 빠진다."""
    out = {}
    for path in glob.glob(os.path.join(run, "s*", "turn-*.jsonl")):
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                if '"task"' not in line:
                    continue
                try:
                    s = (json.loads(line).get("part") or {}).get("state") or {}
                except ValueError:
                    continue
                sid = (s.get("metadata") or {}).get("sessionId")
                if sid:
                    out[sid] = (s.get("input") or {}).get("subagent_type") or "?"
    return out


def build(run):
    with open(os.path.join(run, "ino.csv"), newline="", encoding="utf-8") as f:
        lives = convert((r["t_wall"], r["event"], r["name"]) for r in csv.DictReader(f))
    done, req, nth = collections.defaultdict(list), {}, collections.Counter()
    with open(os.path.join(run, "vllm.log"), encoding="utf-8", errors="ignore") as f:
        for line in f:
            if m := DONE.search(line):
                seq = int(m.group(1))
                done[m.group(2)].append((seq, nth[seq]))
                nth[seq] += 1
            elif m := REQ.search(line):
                req.setdefault(int(m.group(1)), (int(m.group(2)), int(m.group(3))))
    idx = os.path.join(run, "proxy", "index.jsonl")
    idx = idx if os.path.exists(idx) else os.path.join(run, "index.jsonl")
    with open(idx, encoding="utf-8") as f:
        hdr = {int(p["seq"]): {k.lower(): v for k, v in (p.get("headers") or {}).items()} for p in map(json.loads, f)}
    types = sub_types(run)

    rows, used = [], collections.Counter()
    for name, tc, td in lives:
        key = name.split("#")[0].split("@")[3]          # 파일 이름의 4번째 칸 = chunk key
        i, used[key] = used[key], used[key] + 1
        row = [name, tc, td] + [""] * 6
        if i < len(done[key]):
            seq, k = done[key][i]
            h = hdr.get(seq, {})
            sub = int("x-parent-session-id" in h)
            tok, hit = req.get(seq, ("", 0))
            row[3:] = [seq, tok, hit, hit // CHUNK_TOKENS + k, sub,
                       types.get(h.get("x-session-id"), "?") if sub else "main"]
        rows.append(row)
    return rows


if __name__ == "__main__":
    rows = build(sys.argv[1])
    with open(sys.argv[2], "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        w.writerows(rows)
    linked = [r for r in rows if r[3] != ""]
    print(f"수명 {len(rows)}행 · 요청과 이어짐 {len(linked)} · 안 이어짐 {len(rows) - len(linked)}")
    print("sub_type별 chunk:", dict(collections.Counter(r[8] for r in linked)))
    print("길이를 모르는 요청의 chunk:", sum(r[4] == "" for r in linked))
