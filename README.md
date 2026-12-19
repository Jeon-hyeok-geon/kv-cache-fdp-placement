# Coding Agent의 KV Cache 배치 기준에 따른 FDP SSD의 쓰기 증폭 비교

Coding Agent가 작업을 나눠 처리하면 Main agent와 Sub-agent가 쓴 KV Cache를 서로 다른 시점에 회수할 수 있다. 같은 쓰기와 회수 기록에 서로 다른 배치 기준을 적용해, SSD가 공간을 확보하는 과정에서 유효한 데이터를 얼마나 다시 쓰는지 비교했다.

## 실험 조건과 결과

OpenCode 1.18.33, vLLM 0.31.0, Qwen3-1.7B, LMCache 0.5.6으로 요청과 KV 파일 기록을 수집했다. LRU로 수집한 쓰기를 고정하고, 세션의 마지막 응답 시각을 종료 시각으로 추정했다. 종료된 세션의 chunk는 공간이 부족할 때 먼저 회수했다. 쓰기와 회수 순서를 고정하고 쓰기별 Reclaim Unit Handle(RUH)을 바꿔 [WARP](https://www.usenix.org/conference/fast26/presentation/song)에서 재생했다.

**주 비교**에는 64 GiB, 동시 Main agent 세션 32개, RU 256 MiB인 trace 하나를 썼다. 28 MiB chunk 쓰기 9,470건 중 7,203건이 trace 안에서 회수됐다. OP는 목표 Over-provisioning 비율이다. WAF는 SSD 내부 쓰기량을 host 쓰기량으로 나눈 값이다.

| 배치 기준 | RUH 수 | OP 7% WAF | OP 3% WAF |
| --- | ---: | ---: | ---: |
| No hint | 1 | 1.655 | 2.783 |
| Server Hint | 2 | 1.629 | 2.542 |
| Agent Hint | 2 | 1.445 | 2.041 |

- **No hint**는 모든 chunk를 RUH 0에 쓴다.
- **Server Hint**는 system prompt와 tool 정의 안에 온전히 들어가는 chunk를 RUH 0에, 나머지를 RUH 1에 쓴다. 요청에서 재사용한 token 수를 256으로 나눈 몫에 요청별 쓰기 완료 순번을 0부터 더해 위치를 추정했다.
- **Agent Hint**는 요청의 `x-parent-session-id` 헤더가 없으면 RUH 0, 있으면 RUH 1에 쓴다.

같은 수의 RUH를 사용한 Server Hint에 비해 Agent Hint의 WAF가 OP 7%에서 11.3%, OP 3%에서 19.7% 낮았다. 한 trace를 두 OP로 재생한 결과이며 실제 FDP SSD의 수명은 측정하지 않았다.

## 집계 자료

| 파일 | 조건과 비교 방법 |
| --- | --- |
| [hint_comparison.csv](results/hint_comparison.csv) | 위 세 정책의 WAF, GC 복사량(GiB), GC 횟수. OP별로 같은 trace를 비교한다. |
| [oracle_comparison.csv](results/oracle_comparison.csv) | 64·128·256 GiB × 동시 세션 16·32개 × OP 7·3%에서 No hint와 Oracle RUH 4를 비교한다. |

Oracle은 회수된 chunk를 수명이 짧은 순으로 정렬한 뒤 수가 비슷한 세 묶음으로 나눈다. 끝까지 남은 chunk는 네 번째 RUH에 쓴다. 이 방식은 미래의 회수 시각을 이용해 배치 효과를 가늠하는 비교 기준이다.

## 실행과 검증

아래 명령은 저장소 최상위 폴더에서 실행한다. Python 3.12 환경에서 네 테스트를 확인했다. 각 테스트는 자체 예제 데이터를 사용한다. GPU와 NVMe 장치가 필요 없으며 실제 실험을 다시 수행하지 않는다.

```sh
python -X utf8 src/기록/test_kvlink_check.py
python -X utf8 src/변환/test_chunk_info.py
python -X utf8 src/변환/test_ino_to_chunks.py
python -X utf8 src/라벨/test_label.py
```

| 단계 | 소스와 범위 |
| --- | --- |
| 기록 | [prompts_set.py](src/기록/prompts_set.py)는 지시를 구성한다. [kvlink_check.py](src/기록/kvlink_check.py)는 요청과 chunk 기록의 연결을 검사한다. |
| 변환 | [chunk_info.py](src/변환/chunk_info.py)가 요청과 파일을 연결한다. [ino_to_chunks.py](src/변환/ino_to_chunks.py)는 파일 생성과 삭제를 연결한다. |
| 회수와 재생 입력 | [cachesim.py](src/시뮬/cachesim.py)로 회수를 모의하고 [make_trace.py](src/변환/make_trace.py)로 Write와 discard를 시간순으로 배열한다. |
| 분류와 분석 | [role_info.py](src/라벨/role_info.py)는 prompt의 역할 경계를 구한다. [label.py](src/라벨/label.py)는 Oracle을 구성하며 [eta2.py](src/라벨/eta2.py)는 이미 분류된 trace의 수명 순위를 분석한다. |
| 재생 | [replay.py](src/재생/replay.py)는 WARP 가상 머신에서 NVMe Write와 discard를 전송하고 카운터를 읽는다. |

**재현 범위**는 집계 결과 대조와 위 구성 요소의 단위 테스트다. 요청 본문, 세션 식별자, 원본 trace, 서버 전용 수집 도구와 최종 Hint별 RUH 열을 만든 전체 실행 환경은 포함하지 않았다. `role_info.py`의 세 가지 역할 중 주 비교에서는 shared-prefix와 그 밖의 역할로 나눴다. 해당 코드 한 개로 보고서의 두 Hint를 모두 만들 수는 없다.

**장치 주의 사항**  `replay.py`는 저장장치에 직접 쓰고 지정한 범위를 삭제한다. 일반 PC나 운영 중인 장치에서 실행하면 데이터가 손실될 수 있다. 실제 재생은 실험 전용 가상 NVMe 장치를 연결한 WARP VM에서만 수행했다.

