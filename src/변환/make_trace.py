"""변환기: chunks.csv -> trace.csv (재생기 입력).
목적: chunk 1개를 쓰기(W) 행과 삭제(T) 행으로 바꾸고, 시각 순서로 seq를 매긴다.
기능: SSD 위치(lba_start)를 한 번만 정한다. chunk는 같은 크기의 칸(slot)에 놓고, 지워진 칸은 다음 쓰기가 다시 쓴다.
      RUH 열은 No hint(전부 0)만 만든다. 다른 정책 열은 라벨러가 나중에 더한다.
사용: python make_trace.py chunks-6차.csv trace.csv [--chunk-bytes 29360128] [--dev-gib 64] [--random-evict --seed 0]
--random-evict: 대조 시험용. 쓰기와 삭제 행의 위치·개수는 그대로 두고, 삭제할 chunk만 무작위로 고른다(LRU 대신 무작위 삭제).
"""
import argparse, csv, heapq, random

ap = argparse.ArgumentParser()
ap.add_argument("chunks")
ap.add_argument("out")
ap.add_argument("--chunk-bytes", type=int, default=29360128)  # 28 MiB. 서버에서 실제 파일 크기를 확인한다
ap.add_argument("--dev-gib", type=int, default=64)
ap.add_argument("--random-evict", action="store_true")
ap.add_argument("--seed", type=int, default=0)
a = ap.parse_args()

assert a.chunk_bytes % 4096 == 0, "chunk 크기는 4 KiB의 배수여야 한다"
slot_blocks = a.chunk_bytes // 4096          # 칸 1개 = 4 KiB 블록 몇 개
n_slots = a.dev_gib * 2**30 // a.chunk_bytes  # 장치에 들어가는 칸 수

ev = []  # (시각, 0=쓰기/1=삭제, file_id)
rows = [r for r in csv.DictReader(open(a.chunks, encoding="utf-8")) if r["t_create"]]
rows.sort(key=lambda r: float(r["t_create"]))
for i, r in enumerate(rows, 1):
    fid = f"c{i:05d}"
    tc = float(r["t_create"])
    ev.append((tc, 0, fid))
    if r["t_delete"]:
        td = float(r["t_delete"])
        assert td > tc, (fid, tc, td)  # 삭제가 쓰기보다 앞서면 기록이 이상한 것이다
        ev.append((td, 1, fid))
ev.sort()

deletable = {f"c{i:05d}" for i, r in enumerate(rows, 1) if r["t_delete"]}  # 원래 기록에서 지워진 chunk
name_of = {f"c{i:05d}": r["name"] for i, r in enumerate(rows, 1)}
rng, live_del = random.Random(a.seed), []
free, slot_of, live, peak, out_rows = list(range(n_slots)), {}, 0, 0, []
heapq.heapify(free)
first_t = None
for seq, (t, kind, fid) in enumerate(ev, 1):
    if kind == 1 and a.random_evict:
        fid = live_del.pop(rng.randrange(len(live_del)))  # 지워질 것 중 지금 살아 있는 것을 무작위로
    if kind == 0:
        if fid in deletable:
            live_del.append(fid)
        assert free, f"장치 칸이 모자란다: seq {seq}, live {live}"  # 용량 64 GiB에 live가 다 안 들어간다
        slot_of[fid] = heapq.heappop(free)
        live += 1
        peak = max(peak, live)
    else:
        heapq.heappush(free, slot_of[fid])
        live -= 1
        first_t = first_t or seq
    out_rows.append([seq, int(t * 1e9), "WT"[kind], fid, a.chunk_bytes, slot_of[fid] * slot_blocks, 0, name_of[fid]])

with open(a.out, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["seq", "t_ns", "op", "file_id", "bytes", "lba_start", "ruh_nohint", "name"])  # name: hint_label.py가 chunk 정보와 잇는 열쇠
    w.writerows(out_rows)

nw = sum(1 for r in out_rows if r[2] == "W")
print(f"쓰기(W) {nw}행 · 삭제(T) {len(out_rows) - nw}행 · 합계 {len(out_rows)}행")
print(f"칸 크기 {a.chunk_bytes} B · 장치 {a.dev_gib} GiB = 칸 {n_slots}개 · 동시에 살아 있는 최대 chunk {peak}개 ({peak * a.chunk_bytes / 2**30:.1f} GiB, 이용률 {peak / n_slots:.0%})")
print(f"총 쓰기 {nw * a.chunk_bytes / 2**30:.1f} GiB ({nw * a.chunk_bytes / 2**30 / a.dev_gib:.2f} × 용량)")
print(f"첫 삭제 행 seq = {first_t} (그 앞 {first_t - 1}행은 삭제 없는 쓰기뿐)")
print("끝까지 남는 chunk:", live)
if a.random_evict:
    print(f"무작위 삭제(seed={a.seed}): 남은 지울 대상 {len(live_del)}개")
    assert not live_del, "지워져야 할 chunk가 남았다"
