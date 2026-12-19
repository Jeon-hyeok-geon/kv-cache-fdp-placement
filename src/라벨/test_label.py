"""label.py 자체 점검: 작은 trace로 Oracle 라벨(균등 · k-means)이 규칙대로 붙는지 본다.
사용: python test_label.py   (통과하면 "통과"를 출력한다)
"""
import csv, itertools, os, random, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp()


def run(chunks, k, method):
    """chunks = [(file_id, 쓴 시각, 지운 시각 | None)]. 시각은 초 단위로 받아 t_ns로 쓴다. {file_id: RUH}를 돌려준다."""
    ev = [(w, "W", c) for c, w, _ in chunks] + [(d, "T", c) for c, _, d in chunks if d is not None]
    src, out = os.path.join(tmp, "t.csv"), os.path.join(tmp, "o.csv")
    with open(src, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["seq", "t_ns", "op", "file_id", "bytes", "lba_start", "ruh_nohint"])
        for seq, (t, op, c) in enumerate(sorted(ev), 1):
            w.writerow([seq, int(t * 1e9), op, c, 4096, 0, 0])
    subprocess.run([sys.executable, os.path.join(HERE, "label.py"), src, out, "--k", str(k), "--method", method],
                   check=True, capture_output=True)
    col = "ruh_oracle" if method == "equal" else "ruh_kmeans"
    return {r["file_id"]: int(r[col]) for r in csv.DictReader(open(out))}


# 균등, k=3: 수명 10 · 20 · 30 · 40인 4개는 RUH 0,0,1,1, 끝까지 남은 2개는 RUH 2
CHUNKS = [("a", 0, 10), ("b", 1, 21), ("c", 2, 32), ("d", 3, 43), ("e", 4, None), ("f", 5, None)]
assert run(CHUNKS, 3, "equal") == {"a": 0, "b": 0, "c": 1, "d": 1, "e": 2, "f": 2}

# k-means, k=4: 수명 10 · 11 · 12 / 50 · 51 / 100은 덩어리대로 RUH 0 · 1 · 2, 끝까지 남은 것은 RUH 3
life = {"a": 10, "b": 11, "c": 12, "d": 50, "e": 51, "f": 100}
got = run([(c, i, i + x) for i, (c, x) in enumerate(life.items())] + [("g", 9, None)], 4, "kmeans")
assert got == {"a": 0, "b": 0, "c": 0, "d": 1, "e": 1, "f": 2, "g": 3}, got

# k-means가 최적인지: 무작위 수명 9개를 3그룹으로 나눈 결과의 제곱합이 모든 연속 분할 중 최소와 같아야 한다
def ss(g):
    m = sum(g) / len(g)
    return sum((x - m) ** 2 for x in g)


rng = random.Random(1)
for _ in range(20):
    xs = sorted(rng.sample(range(1, 200), 9))
    got = run([(f"c{i}", i, i + x) for i, x in enumerate(xs)], 4, "kmeans")
    groups = [[x for i, x in enumerate(xs) if got[f"c{i}"] == g] for g in range(3)]
    best = min(ss(xs[:i]) + ss(xs[i:j]) + ss(xs[j:]) for i, j in itertools.combinations(range(1, 9), 2))
    assert abs(sum(ss(g) for g in groups) - best) < 1e-6, (xs, groups)
print("통과")
