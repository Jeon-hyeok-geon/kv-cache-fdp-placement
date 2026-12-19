"""질문 묶음 이름 → 질문 목록(한 줄에 하나)을 출력한다. oc_session.sh가 이 출력을 턴마다 한 줄씩 읽는다.

사용: prompts_set.py <prompts.py가 있는 폴더> <묶음>
  <묶음>  prompts.py의 목록 이름(CAUSE 등) | HEAVY:<k> | DJ:<k> | DJ:pool
  HEAVY:<k>  pydicom 200줄 구간 5개를 읽는다. 세션마다 시작 구간이 3칸씩 밀린다. 서로 다른 묶음은 56개다(6차·1b)
  DJ:<k>     django 이슈 1개 + django/ 아래 온전한 200줄 구간 5개. 이슈는 django-issues.jsonl의 (k-1) % 114번째,
             구간은 시드 k로 뽑는다. 같은 k는 항상 같은 질문이다
  DJ:pool    DJ가 고를 수 있는 구간의 수를 출력한다
  AG:<k>     세션 종류 혼합. 시드 k로 종류를 고른다: 짧은 50%(지시 1) · 중간 40%(지시 2~18) · 긴 10%(지시 19~60, 이슈 여러 개 + 수정).
             한 줄 = "대기 초<TAB>지시". 대기는 앞 지시가 끝난 뒤 사람이 생각하는 시간이다(TraceLab: 중앙 1.4분, P90 20.6분).
             대기가 30분을 넘으면 거기서 세션을 끝낸다
  AGC:<k>    AG와 세션 종류 · 지시가 같고, 대기만 세션 안에서 상관된다. log 대기를 AR(1)(잠재 상관 RHO)로 뽑아
             남는 대기의 이웃 상관이 TraceLab v0.0.2 실측(0.40, 30분 넘는 대기에서 세션을 나눔)과 같게 했다. 대기 분포 자체는 AG와 같다
  QA:<k>     AGC와 세션 종류 · 지시 수 · 대기가 같고, 지시만 SWE Atlas의 Codebase Q&A 방식이다(여러 모듈을 추적하고 실행해
             근거를 모아 답한다). sub-agent 호출이나 개수는 적지 않는다. 파일은 고치지 않는다
  QAS:<k>    QA와 세션 · 대기 · 후속 지시가 같고, 이슈마다 첫 지시에서 sub-agent를 필요한 만큼(1~5개) 한 번에 띄워
             조사를 나눠 맡기라고 적는다. 몇 개를 쓸지는 모델이 과제를 보고 정한다. Qwen3-1.7B는 스스로 거의 위임하지 않아
             (pilot-qa 1.2%) frontier 모델의 위임(SWE Atlas: 시행의 96.5%, 평균 2.64개)을 지시로 재현한다
환경변수 DJ_REPO: django를 받은 위치 (기본 /mnt/nvme/kv-exp1/work/django)
"""
import json
import math
import os
import pathlib
import random
import sys

READ = "read 도구로 {f}의 {a}행부터 {b}행까지 200줄을 읽고, 이 부분이 하는 일을 한 문장으로 말해줘. 파일은 수정하지 마."
ISSUES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "django-issues.jsonl")


def dj_pool(repo):
    """(파일, 시작 행) 목록. 200줄이 온전히 있는 구간만 넣는다. 줄 수를 넘는 범위를 요청하면 작은 모델이 도구를 안 부른다(10/11 시험)."""
    pool = []
    for p in sorted(pathlib.Path(repo, "django").rglob("*.py")):
        with open(p, encoding="utf-8", errors="ignore") as fh:
            n = sum(1 for _ in fh)
        rel = p.relative_to(repo).as_posix()
        pool += [(rel, a) for a in range(1, n - 198, 200)]
    return pool


def dj_questions(k, repo, issues_file=ISSUES):
    issues = [json.loads(line) for line in open(issues_file, encoding="utf-8")]
    first = ("django 저장소의 이슈다. 이슈 본문: " + issues[(k - 1) % len(issues)]["text"]
             + " — 이 이슈에서 문제가 되는 기능과 증상을 각각 한 줄로 말해줘. 파일은 수정하지 마.")
    picks = random.Random(k).sample(dj_pool(repo), 5)
    return [first] + [READ.format(f=f, a=a, b=a + 199) for f, a in picks]


# 1.7B 모델은 "django/ 아래에서 찾아 read로 읽어"를 폴더 read로 받아들였다(pilot-ag: read 129회 중 55회). 단계와 200줄 범위를 적는다
# 경로 예("django/db/models/query.py처럼 상대 경로로")를 넣어 보았더니 같은 grep을 18~19번 되풀이했다(main-ag-1, 멈춤). 넣지 않는다
FIND = (" — 다음 순서로 해줘. 1) grep 도구로 이슈에 나온 함수·클래스·설정 이름 하나를 django 폴더에서 검색해줘."
        " 2) 검색 결과에 나온 .py 파일 하나를 read 도구로 열어, 관련된 줄 근처 200줄만 읽어줘."
        " 3) 문제가 되는 기능과 증상을 설명해줘. 파일은 수정하지 마.")
REVIEW = [
    "방금 읽은 코드가 정말 이 이슈와 관련 있는지 검토해줘. 관련이 없으면 grep 도구로 다른 이름을 검색하고, 결과에 나온 .py 파일을 read 도구로 200줄만 읽어줘. 파일은 수정하지 마.",
    "이 이슈가 진짜 버그인지 의도된 동작인지 판단해줘. 근거가 되는 부분을 read 도구로 200줄만 다시 읽고 인용해줘. 파일은 수정하지 마.",
    "무엇이 잘못됐는지 원인을 설명해줘. 그 함수 이름을 grep 도구로 검색해 부르는 곳을 찾고, 영향 범위를 말해줘. 파일은 수정하지 마.",
    "grep 도구로 tests 폴더에서 이 기능의 이름을 검색하고, 결과에 나온 테스트 파일 하나를 read 도구로 200줄만 읽어줘. 어떤 테스트가 이 버그를 잡아야 하는지 말해줘. 파일은 수정하지 마.",
    "이 이슈를 재현하는 짧은 코드 예시를 써줘. 파일은 수정하지 마.",
    "고치는 방법 두 가지를 비교하고 하나를 골라 이유를 말해줘. 파일은 수정하지 마.",
]
# QA: SWE Atlas Codebase Q&A(Appendix K.1)처럼 질문과 일반 단계만 준다. sub-agent를 쓰라는 말은 넣지 않는다
# 1)의 grep → .py 파일 → 200줄 순서는 1.7B가 폴더를 read하던 문제(pilot-ag) 때문에 FIND와 같게 둔다
QA_HEAD = "django 저장소가 현재 폴더에 있다. 아래 이슈에 나온 기능이 지금 코드에서 어떻게 동작하는지 조사해줘. 이슈 본문: "
QA_NEXT = "같은 저장소의 다음 이슈다. 아래 이슈에 나온 기능이 지금 코드에서 어떻게 동작하는지 조사해줘. 이슈 본문: "
QA_ASK = (" — 질문: 이 기능에 관여하는 모듈을 모두 찾아 각각의 처리 경로를 추적하고, 어떤 조건에서 동작이 달라지는지 근거와 함께 설명해줘."
          " 1) grep 도구로 이슈에 나온 이름을 django 폴더에서 검색하고, 결과에 나온 .py 파일을 read 도구로 관련된 줄 근처 200줄씩 읽어줘."
          " 2) 필요하면 짧은 스크립트를 실행하거나 코드 경로를 따라가 근거를 모아줘."
          " 3) 근거가 된 파일과 줄을 함께 적어 답해줘. 파일은 수정하지 마.")
QA_FOLLOW = [
    "앞의 답에서 가장 핵심인 함수 하나를 골라, 그 함수를 부르는 곳을 모두 찾아 각각 어떤 경우에 부르는지 정리해줘. 파일은 수정하지 마.",
    "이 동작을 확인하는 테스트가 tests 폴더 어디에 있는지 찾고, 그 테스트가 어떤 경우를 확인하는지 설명해줘. 필요하면 실행해서 확인해줘. 파일은 수정하지 마.",
    "설정 값이나 데이터베이스 backend에 따라 이 동작이 달라지는지 조사하고, 달라진다면 어느 코드에서 갈리는지 근거와 함께 설명해줘. 파일은 수정하지 마.",
    "이 기능이 호출된 뒤 최종 결과가 나오기까지 거치는 단계를 순서대로 추적하고, 단계마다 파일과 함수를 적어줘. 파일은 수정하지 마.",
    "앞에서 설명한 내용을 짧은 스크립트로 실행해 확인하고, 예상과 다른 결과가 있으면 원인을 코드에서 찾아줘. 파일은 수정하지 마.",
    "이슈에서 말한 문제가 지금 코드에서도 생기는지 판단하고, 생기지 않는다면 어느 코드가 막고 있는지 근거와 함께 설명해줘. 파일은 수정하지 마.",
]
QA_MORE = "앞의 조사에서 아직 확인하지 않은 관련 모듈을 하나 더 찾아 추적하고, 지금까지의 답에 더할 내용을 근거와 함께 말해줘. 파일은 수정하지 마."
QA_WRAP = ["지금까지 조사한 내용으로 이 기능의 동작을 짧게 정리해줘. 근거가 된 파일과 줄을 함께 적어줘. 파일은 수정하지 마.",
           "정리한 내용 중 근거가 약한 부분 하나를 골라 실행이나 코드 추적으로 다시 확인해줘. 파일은 수정하지 마."]
# QAS: 이슈마다 첫 지시에서 sub-agent를 쓰게 한다. 몇 개를 쓸지는 모델이 과제를 보고 정한다(상한 5 = Anthropic Research의 3~5개 병렬)
# 11/28 pilot-qas는 개수를 2~3개로 정해 준 이전 판으로 돌렸다(서버 prompts_set.py.bak-qasfixed)
QAS_ASK = (" — 질문: 이 기능에 관여하는 모듈을 모두 찾아 각각의 처리 경로를 추적하고, 어떤 조건에서 동작이 달라지는지 근거와 함께 설명해줘."
           " 이 질문을 나눠 조사할 수 있으면, task 도구로 필요한 만큼(1~5개) sub-agent를 한 번에 띄워 맡겨줘."
           " 예: 코드 경로 추적, 관련 테스트 찾기, 실행 확인."
           " sub-agent들의 결과를 모아 근거가 된 파일과 줄을 함께 적어 답해줘. 파일은 수정하지 마.")
MORE = "관련된 다른 이름을 grep 도구로 검색하고, 결과에 나온 .py 파일 하나를 read 도구로 200줄만 읽어줘. 지금까지의 분석에 더할 내용을 말해줘. 파일은 수정하지 마."
FIX = ["지금까지 분석한 대로 edit 도구로 코드를 고쳐줘.",
       "고친 파일을 read 도구로 고친 줄 근처 200줄만 다시 읽고, 이슈가 해결됐는지 설명해줘."]
THINK_MU, THINK_SIGMA = math.log(84), (math.log(1236) - math.log(84)) / 1.2816   # lognormal: 중앙 84초, P90 1,236초
RHO = 0.475   # AGC: 잠재 AR(1) 상관. 30분에서 잘린 뒤 남는 이웃 대기의 log 상관이 0.40(TraceLab v0.0.2 실측)이 되는 값


def ag_questions(k, issues_file=ISSUES, rho=0.0, qa=False, sub=False):
    """세션 k의 [(대기 초, 지시)] 목록. 같은 k는 늘 같은 목록이다. rho > 0이면 대기가 세션 안에서 상관된다(AGC).
    qa=True면 지시만 Codebase Q&A로 바꾼다. 난수를 같은 순서로 써서 세션 종류 · 지시 수 · 대기는 같은 k의 AG(C)와 같다.
    sub=True(qa와 함께)면 이슈마다 첫 지시에 sub-agent를 필요한 만큼(1~5개) 띄우라고 적는다(QAS)."""
    first, nxt, ask, follow, more, wrap = ((QA_HEAD, QA_NEXT, QAS_ASK if sub else QA_ASK, QA_FOLLOW, QA_MORE, QA_WRAP) if qa else
        ("django 저장소의 이슈다. 이슈 본문: ", "같은 저장소의 다음 이슈다. 이슈 본문: ", FIND, REVIEW, MORE, FIX))
    issues = [json.loads(line)["text"].replace("\t", " ") for line in open(issues_file, encoding="utf-8")]
    rng = random.Random(k)
    issue = lambda j: issues[(k - 1 + j) % len(issues)]
    r = rng.random()
    if r < 0.5:                                   # 짧은 세션: 찾아 읽기
        qs = [first + issue(0) + ask]
    elif r < 0.9:                                 # 중간 세션: + 검토 · 원인 설명 (QA: 후속 조사)
        n = rng.randint(2, 18)
        qs = [first + issue(0) + ask] + (follow + [more] * n)[:n - 1]
    else:                                         # 긴 세션: 이슈마다 찾기 → 검토 → 수정 (QA: 조사 → 후속 조사 → 정리)
        n, qs, j = rng.randint(19, 60), [], 0
        while len(qs) < n:
            qs += [(first if j == 0 else nxt) + issue(j) + ask] + follow[:rng.randint(2, 4)] + wrap
            j += 1
        qs = qs[:n]
    out = [(0, qs[0])]
    z = rng.gauss(0, 1) if rho else 0.0
    for q in qs[1:]:
        if rho:   # AR(1) on log 대기: 분포는 그대로, 이웃 대기끼리만 닮는다
            w = max(1, round(math.exp(THINK_MU + THINK_SIGMA * z)))
            z = rho * z + math.sqrt(1 - rho * rho) * rng.gauss(0, 1)
        else:
            w = max(1, round(rng.lognormvariate(THINK_MU, THINK_SIGMA)))
        if w > 1800:                              # 30분 넘게 자리를 비우면 세션이 끝난 것으로 본다
            break
        out.append((w, q))
    return out


def main(scripts_dir, name):
    if name.startswith("QAS:"):
        return [f"{w}\t{q}" for w, q in ag_questions(int(name.split(":")[1]), rho=RHO, qa=True, sub=True)]
    if name.startswith("QA:"):
        return [f"{w}\t{q}" for w, q in ag_questions(int(name.split(":")[1]), rho=RHO, qa=True)]
    if name.startswith(("AG:", "AGC:")):
        k = int(name.split(":")[1])
        return [f"{w}\t{q}" for w, q in ag_questions(k, rho=RHO if name.startswith("AGC:") else 0.0)]
    if name.startswith("DJ:"):
        repo = os.environ.get("DJ_REPO", "/mnt/nvme/kv-exp1/work/django")
        arg = name.split(":")[1]
        return [str(len(dj_pool(repo)))] if arg == "pool" else dj_questions(int(arg), repo)
    sys.path.insert(0, scripts_dir)
    import prompts as p
    if name.startswith("HEAVY:"):
        k, reads = int(name.split(":")[1]), p._heavy_reads()
        picks = [reads[(3 * k + j) % len(reads)] for j in range(5)]  # 3칸씩 밀어 세션마다 시작 구간이 다르다
        return [p.CAUSE[0]] + [READ.format(f="pydicom/" + f, a=a, b=a + 199) for f, a in picks]
    return getattr(p, name)


if __name__ == "__main__":
    print("\n".join(main(sys.argv[1], sys.argv[2])))
