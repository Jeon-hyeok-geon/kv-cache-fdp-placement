"""재생기 v0: trace.csv를 WARP(FDP SSD)에 쓰기 · 삭제 명령으로 재생하고 구간 WAF를 stats.csv에 남긴다.
목적: 같은 기록을 정책(RUH 열)만 바꿔 다시 재생해 WAF와 재생 속도를 잰다.
기능: 쓰기 행 -> `nvme write`(배치 지시 DTYPE=2, DSPEC=RUH 번호). 한 chunk를 --piece-kib 조각으로 나눠 보낸다.
      조각 크기: WARP VM은 한 명령에 512 KiB까지 받는다(max_segments 128 x 4 KiB). 1 MiB부터 Invalid argument.
      삭제 행 -> `blkdiscard`(범위 삭제). 일정 쓰기량마다 `nvme fdp stats`를 읽어 구간 WAF = dMBMW / dHBMW를 계산한다.
사용 (WARP VM 안, root): python3 replay.py trace.csv --col ruh_nohint --out stats.csv [--limit N] [--dry-run]
shortcut: 중간에 멈추면 처음부터 다시 돌린다(재개 기능 없음). 재생이 길어지면 그때 추가한다.
"""
import argparse, csv, os, re, socket, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("trace")
ap.add_argument("--col", default="ruh_nohint")            # 쓸 RUH 열 이름
ap.add_argument("--out", default="stats.csv")
ap.add_argument("--limit", type=int, default=0)           # 앞에서 N행만 (0 = 전부)
ap.add_argument("--piece-kib", type=int, default=512)     # 쓰기 명령 1개의 크기. VM에서 512 KiB까지 성공을 확인했다
ap.add_argument("--poll-gib", type=float, default=1.0)    # 이만큼 쓸 때마다 stats를 읽는다
ap.add_argument("--ng", default="/dev/ng0n1")
ap.add_argument("--blk", default="/dev/nvme0n1")
ap.add_argument("--dry-run", action="store_true")         # 명령을 실행하지 않고 개수만 센다 (노트북 시험용)
a = ap.parse_args()

rows = list(csv.DictReader(open(a.trace, encoding="utf-8")))
if a.limit:
    rows = rows[:a.limit]
piece = a.piece_kib * 1024
span = max(int(r["lba_start"]) * 4096 + int(r["bytes"]) for r in rows)

if a.dry_run:
    lba = 512
else:
    assert socket.gethostname() == "fvm", "WARP VM(fvm) 안이 아니다: 호스트의 실제 SSD에 쓰지 않도록 멈춘다"
    assert subprocess.run(["findmnt", a.blk], capture_output=True).returncode != 0, "마운트되어 있다: 멈춘다"
    lba = int(open(f"/sys/block/{os.path.basename(a.blk)}/queue/logical_block_size").read())
    dev_bytes = int(open(f"/sys/block/{os.path.basename(a.blk)}/size").read()) * 512
    assert span <= dev_bytes, f"장치({dev_bytes} B)가 trace가 쓰는 범위({span} B)보다 작다"
zero = "/tmp/replay-zero.bin"
if not a.dry_run and not (os.path.exists(zero) and os.path.getsize(zero) == piece):
    open(zero, "wb").write(bytes(piece))

n_cmd = {"write": 0, "discard": 0}


def run(cmd, kind):
    n_cmd[kind] += 1
    if a.dry_run:
        if n_cmd[kind] <= 2:
            print("  (dry-run)", " ".join(cmd))
        return
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)


fake = [0]


def stats():
    """(HBMW, MBMW, MBE)를 읽는다."""
    if a.dry_run:
        fake[0] += 1
        return fake[0] * 10**9, fake[0] * 10**9, 0
    out = subprocess.run(["nvme", "fdp", "stats", a.ng, "-e", "1"], capture_output=True, text=True, check=True).stdout
    v = []
    for k in ("hbmw", "mbmw", "mbe"):
        m = re.search(k + r"\W+(0x[0-9a-fA-F]+|\d+)", out, re.I)
        assert m, f"stats 출력에서 {k}를 못 찾았다:\n{out}"
        v.append(int(m.group(1), 0))
    return tuple(v)


def do_write(off4k, nbytes, pid):
    base, done = off4k * 4096, 0
    while done < nbytes:
        n = min(piece, nbytes - done)
        run(["nvme", "write", a.ng, f"--start-block={(base + done) // lba}", f"--block-count={n // lba - 1}",
             f"--data-size={n}", f"--data={zero}", "--dir-type=2", f"--dir-spec={pid}"], "write")
        done += n


t0 = time.time()
h0, m0, e0 = stats()
poll_bytes, host, last_host, prev = a.poll_gib * 2**30, 0, 0, (h0, m0)
with open(a.out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["seq", "sec", "host_gib", "hbmw", "mbmw", "mbe", "interval_waf"])
    w.writerow([0, 0, 0, 0, 0, 0, ""])
    for r in rows:
        nbytes, off4k = int(r["bytes"]), int(r["lba_start"])
        if r["op"] == "W":
            do_write(off4k, nbytes, int(r[a.col]))
            host += nbytes
        else:
            run(["blkdiscard", "-o", str(off4k * 4096), "-l", str(nbytes), a.blk], "discard")
        if host - last_host >= poll_bytes:
            h, m, e = stats()
            dh, dm = h - prev[0], m - prev[1]
            w.writerow([r["seq"], round(time.time() - t0, 1), round(host / 2**30, 2), h - h0, m - m0, e - e0,
                        round(dm / dh, 3) if dh else ""])
            f.flush()
            prev, last_host = (h, m), host
            print(f"seq {r['seq']}/{rows[-1]['seq']} · 쓴 양 {host / 2**30:.1f} GiB · {time.time() - t0:.0f}초 · 구간 WAF {dm / dh if dh else 0:.3f}", flush=True)

h, m, e = stats()
sec = time.time() - t0
print(f"끝: {len(rows)}행 · 쓰기 명령 {n_cmd['write']}개 · 삭제 명령 {n_cmd['discard']}개 · {sec:.0f}초 · 평균 {host / 2**20 / max(sec, 1):.0f} MiB/s")
print(f"누적 WAF = {(m - m0) / (h - h0) if h - h0 else 0:.3f} (HBMW {h - h0} · MBMW {m - m0} · MBE {e - e0})")
