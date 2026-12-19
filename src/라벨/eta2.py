"""정책마다 chunk 수명의 순위 eta²를 잰다. 정보로 나눈 묶음(RUH)이 chunk 수명 차이를 얼마나 설명하는지 보는 값이다(0~1).
목적: Hint마다 WAF가 다르게 줄어든 이유가 "정보가 수명을 얼마나 잘 가르는가"로 설명되는지 본다. WARP 재생 없이 계산된다.
기능: 수명 = 퇴출(T) 행 시각 − 쓰기(W) 행 시각. 끝까지 퇴출되지 않은 chunk는 수명을 무한대로 본다.
      수명을 짧은 순 순위로 바꾼다(같은 값은 평균 순위, 무한대 chunk는 모두 공동 가장 긴 순위).
      순위로 eta² = 묶음 간 제곱합 ÷ 전체 제곱합을 잰다. 묶음은 라벨 파일의 RUH 열 그대로다.
      이 값은 Kruskal–Wallis H의 효과 크기 ε²_R = H / (n − 1)과 같다(R effectsize의 rank_epsilon_squared, Tomczak & Tomczak 2014).
      H = (n − 1) × 순위 묶음 간 제곱합 ÷ 순위 전체 제곱합이기 때문이다. 아래 점검이 교과서 식의 H(같은 값 보정 포함)로 이를 확인한다.
사용: python3 eta2.py <기록 폴더>   (폴더 안 hint-k2.csv · agent-k4.csv · oracle-k4.csv를 읽는다)
"""
import csv, os, sys
from collections import Counter

POLICIES = [  # (이름, 라벨 파일, RUH 열)
    ("요청 본문", "hint-k2.csv", "ruh_body"),
    ("Sub-agent 여부", "agent-k4.csv", "ruh_sub2"),
    ("Agent Hint", "agent-k4.csv", "ruh_agent4"),
    ("Oracle RUH 2", "hint-k2.csv", "ruh_oracle2"),
    ("Oracle RUH 4", "oracle-k4.csv", "ruh_oracle"),
]
INF = float("inf")


def eta2(pairs):
    """pairs: [(묶음, 값)] -> eta² = 묶음 간 제곱합 ÷ 전체 제곱합"""
    m = sum(v for _, v in pairs) / len(pairs)
    groups = {}
    for k, v in pairs:
        groups.setdefault(k, []).append(v)
    sst = sum((v - m) ** 2 for _, v in pairs)
    ssb = sum(len(g) * (sum(g) / len(g) - m) ** 2 for g in groups.values())
    return ssb / sst


def ranks(vals):
    """짧은 순 순위(1부터). 같은 값은 평균 순위"""
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    r, i = [0.0] * len(vals), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def rank_eta2(pairs):
    return eta2(list(zip([k for k, _ in pairs], ranks([v for _, v in pairs]))))


def kw_epsilon2(pairs):
    """점검용 교과서 식: H = 12/(n(n+1)) Σ R_i²/n_i − 3(n+1), 같은 값 보정 H ÷ (1 − Σ(t³ − t)/(n³ − n)), ε² = H/(n − 1)"""
    vals = [v for _, v in pairs]
    n, R, cnt = len(vals), Counter(), Counter(k for k, _ in pairs)
    for (k, _), x in zip(pairs, ranks(vals)):
        R[k] += x
    H = 12 / (n * (n + 1)) * sum(R[k] ** 2 / cnt[k] for k in R) - 3 * (n + 1)
    H /= 1 - sum(t ** 3 - t for t in Counter(vals).values()) / (n ** 3 - n)
    return H / (n - 1)


def pairs(path, col):
    """라벨 trace -> chunk마다 (RUH, 수명 ns). 끝까지 퇴출되지 않으면 무한대"""
    rows = list(csv.DictReader(open(path)))
    w = {r["file_id"]: r for r in rows if r["op"] == "W"}
    t = {r["file_id"]: int(r["t_ns"]) for r in rows if r["op"] == "T"}
    assert len(w) == sum(r["op"] == "W" for r in rows) and set(t) <= set(w)  # chunk 하나에 쓰기 1번, 퇴출은 쓴 chunk만
    return [(r[col], t[f] - int(r["t_ns"]) if f in t else INF) for f, r in w.items()]


assert eta2([("a", 5), ("a", 5), ("b", 20), ("b", 20)]) == 1  # 묶음만 알면 수명을 안다
assert eta2([("a", 5), ("a", 20), ("b", 5), ("b", 20)]) == 0  # 묶음이 수명과 관계없다
_ex = [("a", 5), ("a", 15), ("b", 20), ("b", INF)]  # 순위 1 · 2 · 3 · 4 -> 0.8
assert abs(rank_eta2(_ex) - 0.8) < 1e-12 and abs(kw_epsilon2(_ex) - 0.8) < 1e-12
_tie = [("a", 1), ("a", INF), ("b", INF), ("b", INF), ("c", 3)]  # 같은 값(무한대 3개)이 있어도 두 식이 같다
assert abs(rank_eta2(_tie) - kw_epsilon2(_tie)) < 1e-12

if __name__ == "__main__":
    for name, f, col in POLICIES:
        p = pairs(os.path.join(sys.argv[1], f), col)
        e = rank_eta2(p)
        assert abs(e - kw_epsilon2(p)) < 1e-6
        print("%s\t%.3f\t(chunk %d, 묶음 %d, 무한대 %d)" % (name, e, len(p), len({k for k, _ in p}), sum(v == INF for _, v in p)))
