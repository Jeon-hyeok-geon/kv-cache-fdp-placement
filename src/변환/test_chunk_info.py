"""chunk_info.py 자체 점검: 작은 가짜 기록 폴더로 chunk ↔ 요청 · sub-agent 종류 연결을 확인한다. 사용: python test_chunk_info.py"""
import json, os, tempfile
from chunk_info import build

d = tempfile.mkdtemp()
os.makedirs(os.path.join(d, "proxy")); os.makedirs(os.path.join(d, "s001"))
n = lambda k: f"Qwen-Qwen3-1.7B@1@0@{k}@bfloat16.pt"
with open(os.path.join(d, "ino.csv"), "w", encoding="utf-8") as f:
    f.write("t_wall,event,name\n"
            f"1,CREATE,{n('a')}\n1,OPEN,{n('a')}\n2,CREATE,{n('b')}\n3,DELETE,{n('a')}\n"
            f"4,CREATE,{n('a')}\n5,CREATE,{n('c')}\n")
with open(os.path.join(d, "vllm.log"), "w", encoding="utf-8") as f:
    f.write("LMCache INFO: Reqid: chatcmpl-kvp1-aaaa, Total tokens 3000, Inference Engine computed tokens: 0, LMCache hit tokens: 0, need to load: 0\n"
            "KVLINK t=1.1 req=chatcmpl-kvp1-aaaa key=a event=disk_done (x)\n"
            "KVLINK t=2.1 req=chatcmpl-kvp1-aaaa key=b event=disk_done (x)\n"
            "LMCache INFO: Reqid: chatcmpl-kvp2-bbbb, Total tokens 9000, Inference Engine computed tokens: 0, LMCache hit tokens: 512, need to load: 512\n"
            "KVLINK t=4.1 req=chatcmpl-kvp2-bbbb key=x event=skip_exists (x)\n"
            "KVLINK t=4.2 req=chatcmpl-kvp2-bbbb key=a event=disk_done (x)\n")
with open(os.path.join(d, "proxy", "index.jsonl"), "w", encoding="utf-8") as f:
    f.write(json.dumps({"seq": 1, "headers": {"x-session-id": "ses_main"}}) + "\n")
    f.write(json.dumps({"seq": 2, "headers": {"x-session-id": "ses_child", "x-parent-session-id": "ses_main"}}) + "\n")
with open(os.path.join(d, "s001", "turn-1.jsonl"), "w", encoding="utf-8") as f:
    f.write(json.dumps({"part": {"tool": "task", "state": {"input": {"subagent_type": "explore"},
                                                           "metadata": {"sessionId": "ses_child"}}}}) + "\n")

rows = build(d)
assert [r[0] for r in rows] == [n("a"), n("b"), n("a") + "#2", n("c")], rows
assert rows[0][1:3] == ["1", "3"] and rows[2][2] == "", "수명은 CREATE ~ 같은 이름의 다음 DELETE"
assert rows[0][3:] == [1, 3000, 0, 0, 0, "main"], rows[0]          # 요청 1의 첫 chunk
assert rows[1][3:] == [1, 3000, 0, 1, 0, "main"], rows[1]          # 요청 1의 두 번째 chunk → pos 1
assert rows[2][3:] == [2, 9000, 512, 2, 1, "explore"], rows[2]     # 두 번째 a는 요청 2. pos = 512 ÷ 256 + 0. skip은 세지 않는다
assert rows[3][3:] == [""] * 6, "disk_done이 없는 chunk는 빈칸"
print("통과")
