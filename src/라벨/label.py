"""라벨러: trace.csv에 정책별 RUH 열을 더한다. 지금은 Oracle 두 가지(균등 `ruh_oracle`, k-means `ruh_kmeans`)를 만든다.
목적: 실제 수명을 아는 이상적 배치(Oracle)를 만들어 No hint와 WAF를 비교한다.
기능: 수명 = 삭제(T) 행 시각 - 쓰기(W) 행 시각. 지워진 chunk를 수명으로 k-1그룹에 나눠 RUH 0~k-2를 주고
      (짧을수록 작은 번호), 끝까지 안 지워진 chunk는 마지막 RUH(k-1) 하나에 모은다(결정 36).
      --method equal : 수명이 짧은 순으로 같은 개수씩 나눈다(기본, 열 ruh_oracle).
      --method kmeans: optimal 1-D k-means(Ckmeans.1d.dp와 같은 DP)로 그룹 안 수명 제곱합이 가장 작게 나눈다(열 ruh_kmeans).
                       경계는 p99.5에서 자른 수명으로 정한다(아주 긴 꼬리 몇 개가 그룹 하나를 차지하지 않게. 11/19 [제안]).
      수명은 입력 trace의 삭제 행에서 읽는다. trace-random.csv도 그 파일의 삭제 순서가 기준이다.
사용: python label.py trace.csv trace-oracle.csv [--k 8] [--method equal|kmeans]   (k = RUH 개수, WARP는 8개)
shortcut: 수명을 시계 시간(t_ns) 차로 잰다. 대기 구간이 수명을 부풀리면 순서(seq) 기준으로 바꾼다.
"""
import argparse, bisect, csv, math


def kmeans1d(xs, ws, k):
    """정렬된 서로 다른 값 xs(개수 ws)를 연속 구간 k개로 나눠 가중 제곱합이 최소인 각 구간의 시작 위치를 돌려준다.
    D[m][i] = min_j D[m-1][j-1] + cost(j, i). 최적 j가 i에 대해 단조라 분할 정복으로 푼다(O(k n log n))."""
    n = len(xs)
    assert n >= k, f"서로 다른 수명 {n}개로 {k}그룹을 만들 수 없다"
    mu = sum(x * w for x, w in zip(xs, ws)) / sum(ws)   # 가운데로 옮겨 제곱합 계산의 자리수 손실을 줄인다
    pw, px, pq = [0.0], [0.0], [0.0]
    for x, w in zip(xs, ws):
        pw.append(pw[-1] + w); px.append(px[-1] + w * (x - mu)); pq.append(pq[-1] + w * (x - mu) ** 2)

    def cost(j, i):   # xs[j..i] 한 그룹의 제곱합
        s = px[i + 1] - px[j]
        return pq[i + 1] - pq[j] - s * s / (pw[i + 1] - pw[j])

    prev = [cost(0, i) for i in range(n)]
    back = []
    for m in range(2, k + 1):
        cur, arg = [math.inf] * n, [0] * n
        stack = [(m - 1, n - 1, m - 1, n - 1)]
        while stack:
            lo, hi, olo, ohi = stack.pop()
            if lo > hi:
                continue
            mid = (lo + hi) // 2
            for j in range(olo, min(mid, ohi) + 1):
                v = prev[j - 1] + cost(j, mid)
                if v < cur[mid]:
                    cur[mid], arg[mid] = v, j
            stack += [(lo, mid - 1, olo, arg[mid]), (mid + 1, hi, arg[mid], ohi)]
        back.append(arg)
        prev = cur
    starts, i = [], n - 1
    for arg in reversed(back):
        starts.append(arg[i])
        i = arg[i] - 1
    return [0] + starts[::-1]


ap = argparse.ArgumentParser()
ap.add_argument("trace")
ap.add_argument("out")
ap.add_argument("--k", type=int, default=8)
ap.add_argument("--method", choices=["equal", "kmeans"], default="equal")
a = ap.parse_args()
col = "ruh_oracle" if a.method == "equal" else "ruh_kmeans"

with open(a.trace, newline="", encoding="utf-8") as f:
    rd = csv.DictReader(f)
    fields, rows = rd.fieldnames, list(rd)

t_w, t_d = {}, {}
for r in rows:
    (t_w if r["op"] == "W" else t_d)[r["file_id"]] = int(r["t_ns"])
assert len(t_w) == sum(r["op"] == "W" for r in rows), "같은 file_id를 두 번 썼다"
assert set(t_d) <= set(t_w), "쓰기 없이 삭제된 file_id가 있다"
assert all(t_d[c] >= t_w[c] for c in t_d), "삭제가 쓰기보다 앞선 file_id가 있다"

dead = sorted(t_d, key=lambda c: (t_d[c] - t_w[c], c))  # 수명 짧은 순, 같으면 file_id 순
if a.method == "equal":
    ruh = {c: i * (a.k - 1) // len(dead) for i, c in enumerate(dead)}
else:
    life = [(t_d[c] - t_w[c]) / 1e9 for c in dead]
    clip = life[math.ceil(0.995 * len(life)) - 1]           # p99.5 (nearest-rank)
    vals = sorted({min(x, clip) for x in life})
    cnt = {}
    for x in life:
        cnt[min(x, clip)] = cnt.get(min(x, clip), 0) + 1
    starts = kmeans1d(vals, [cnt[v] for v in vals], a.k - 1)
    lows = [vals[s] for s in starts]                         # 그룹마다 가장 짧은 수명
    ruh = {c: bisect.bisect_right(lows, min(x, clip)) - 1 for c, x in zip(dead, life)}
    print("k-means 경계(초): " + " / ".join(f"{v:.1f}" for v in lows[1:]) + f" · p99.5 자름 {clip:.1f}초")

fields = [c for c in fields if c != col] + [col]
with open(a.out, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    for r in rows:
        r[col] = ruh.get(r["file_id"], a.k - 1)
        w.writerow(r)

print(f"쓰기 {len(t_w)}개 · 지워진 {len(dead)}개 · 끝까지 남은 {len(t_w) - len(dead)}개")
ss = 0.0
for b in range(a.k - 1):
    ls = [(t_d[c] - t_w[c]) / 1e9 for c in dead if ruh[c] == b]
    if ls:
        m = sum(ls) / len(ls)
        ss += sum((x - m) ** 2 for x in ls)
        print(f"RUH {b}: chunk {len(ls)}개, 수명 {min(ls):.1f}~{max(ls):.1f}초, std {math.sqrt(sum((x - m) ** 2 for x in ls) / len(ls)):.1f}초")
print(f"RUH {a.k - 1}: chunk {len(t_w) - len(dead)}개 (끝까지 남음)")
print(f"그룹 안 퍼짐 SS/n {ss / len(dead):,.0f} (초²)")
