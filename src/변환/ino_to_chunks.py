"""inotify 기록(ino.csv)을 수명마다 한 행인 chunks.csv로 바꾼다.
목적: 같은 이름의 chunk가 지워졌다가 다시 써지면 서버 one_row.py의 chunks.csv는 한 행으로 합친다(django 기록에서 332개).
      make_trace.py에 넣을 입력을 inotify 원본에서 수명 단위로 다시 만든다.
기능: CREATE마다 새 행을 열고 같은 이름의 다음 DELETE에서 닫는다. 두 번째 수명부터 이름 뒤에 #2, #3을 붙인다.
      끝까지 안 지워진 chunk는 t_delete가 빈칸이다. 열은 make_trace.py가 읽는 name · t_create · t_delete만 쓴다.
사용: python ino_to_chunks.py ino.csv chunks.csv
"""
import csv, sys


def convert(events):
    """(시각, 사건, 이름)을 기록 순서대로 받아 [이름, t_create, t_delete] 행 목록을 돌려준다."""
    rows, live, seen = [], {}, {}
    for t, ev, name in events:
        if ev == "CREATE":
            assert name not in live, f"지우기 전에 다시 만들어졌다: {name}"
            seen[name] = seen.get(name, 0) + 1
            live[name] = len(rows)
            rows.append([name if seen[name] == 1 else f"{name}#{seen[name]}", t, ""])
        elif ev == "DELETE":
            assert name in live, f"만들어지지 않은 chunk를 지웠다: {name}"
            rows[live.pop(name)][2] = t
    return rows


if __name__ == "__main__":
    src, out = sys.argv[1], sys.argv[2]
    with open(src, newline="", encoding="utf-8") as f:
        rows = convert((r["t_wall"], r["event"], r["name"]) for r in csv.DictReader(f))
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name", "t_create", "t_delete"])
        w.writerows(rows)
    dead = sum(1 for r in rows if r[2])
    print(f"수명 {len(rows)}행 · 지워짐 {dead} · 끝까지 남음 {len(rows) - dead} · 다시 써진 수명 {sum('#' in r[0] for r in rows)}")
