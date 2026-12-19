# Coding Agent의 KV Cache 배치 기준에 따른 FDP SSD의 쓰기 증폭 비교

Coding Agent가 작업을 나눠 처리하면 Main agent와 Sub-agent가 쓴 KV Cache를 서로 다른 시점에 회수할 수 있다. 같은 쓰기와 회수 기록에 서로 다른 배치 기준을 적용해, SSD가 공간을 확보하는 과정에서 유효한 데이터를 얼마나 다시 쓰는지 비교했다.

**[WARP](https://github.com/MoatLab/WARP-earlyaccess)는 가상 FDP SSD를 제공하고, 이 저장소의 [replay.py](src/재생/replay.py)는 그 장치에 명령을 보내는 Python 프로그램이다.** 결과를 대조하려면 아래 CSV 두 개를 열면 된다. 장치 없이 실행 과정을 확인하려면 1절의 `--dry-run` 예제를 사용한다. 2~5절에는 본실험 환경, 입력 생성, 재생과 지표 계산 방법을 정리했다.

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

## 1. 장치 없이 재생기 확인

저장소를 내려받아 최상위 폴더에서 실행한다. Python 3.12와 표준 라이브러리만 사용한다. 아래 Bash 예제는 보고서 부록 A에 실은 쓰기 한 건에서 명령 생성에 필요한 열만 추렸다. 요청 본문, 파일 이름, 세션 ID와 시각은 포함하지 않았다.

```bash
demo=$(mktemp -d)
printf '%s\n' 'seq,op,bytes,lba_start,ruh_nohint,ruh_oracle' \
  '731,W,29360128,5232640,0,3' > "$demo/example.csv"

python3 -X utf8 src/재생/replay.py "$demo/example.csv" --dry-run \
  --col ruh_nohint --out "$demo/nohint.csv"
python3 -X utf8 src/재생/replay.py "$demo/example.csv" --dry-run \
  --col ruh_oracle --out "$demo/oracle.csv"
```

같은 주소의 28 MiB 쓰기를 512 KiB씩 나누므로 두 번 모두 쓰기 명령 56개와 삭제 명령 0개가 표시된다. 첫 번째 실행의 `--dir-spec`은 0, 두 번째 실행은 3이다. 이 예시는 No hint와 Oracle RUH 4의 경로 차이를 보여 준다. `--dry-run`은 명령을 출력하고 모의 카운터를 사용한다. 출력된 WAF는 측정값으로 사용할 수 없다.

**구성 요소 점검**  아래 네 테스트는 자체 예제 데이터로 요청과 파일의 연결, 생성·삭제 처리, Oracle 분류를 검사한다.

```sh
python -X utf8 src/기록/test_kvlink_check.py
python -X utf8 src/변환/test_chunk_info.py
python -X utf8 src/변환/test_ino_to_chunks.py
python -X utf8 src/라벨/test_label.py
```

## 2. 실험에 사용한 WARP 환경

[FAST 2026 논문](https://www.usenix.org/conference/fast26/presentation/song)과 [MoatLab의 WARP-earlyaccess](https://github.com/MoatLab/WARP-earlyaccess/tree/fdp)를 참고했다. 수집 서버에서 OpenCode와 LLM을 실행했다. 재생 단계에서는 Linux host에서 FEMU 기반 WARP를 구동하고, guest VM 안에서 가상 장치를 대상으로 Python 재생기를 실행했다. 이때 GPU로 추론을 다시 수행하지 않는다.

1. **Host**에서 WARP-earlyaccess의 `fdp` 브랜치를 준비한다. [빌드 안내](https://github.com/MoatLab/WARP-earlyaccess/blob/fdp/README.md)에 따라 `build-femu`에서 스크립트를 복사하고 의존성을 준비한 뒤 `femu-compile.sh`로 빌드한다. KVM을 사용할 수 있는 환경과 부팅용 Linux guest 이미지를 준비한다.
2. [가상 장치 설정 예시](https://github.com/MoatLab/WARP-earlyaccess/blob/fdp/femu-scripts/run-fdp-RU256.sh)를 참고해 시험용 namespace의 논리 용량, RU 크기와 물리 RU 수를 아래 표의 값으로 맞춘다. 예시 스크립트의 기본 용량과 이 실험의 조건은 다르다.
3. **Guest**에는 Python 3, FDP를 지원하는 nvme-cli, util-linux의 `findmnt`와 `blkdiscard`가 필요하다. 부팅용 디스크와 분리된 시험용 가상 NVMe namespace를 확인한다. 정책 또는 OP를 바꿀 때마다 새 VM에서 재생한다.

| 항목 | 실험 설정 |
| --- | --- |
| 논리 용량과 RU 크기 | 64 GiB와 256 MiB, 128 GiB와 512 MiB, 256 GiB와 1 GiB. 모두 논리 RU 256개에 해당한다. |
| 목표 OP | 7%는 물리 RU 274개, 3%는 264개다. 각각 18개와 8개를 논리 용량에 더했다. |
| FDP | Reclaim Group 1개와 RUH 8개를 제공한다. No hint는 1개, 두 Hint의 주 비교에는 2개씩 사용했다. |
| GC | Persistently Isolated 방식으로 기존 RUH를 유지했다. Background GC와 Foreground GC의 RU 할당률 임계값은 각각 90%, 99%다. |
| 주 비교 | 64 GiB, 동시 Main agent 세션 32개, 쓰기 9,470건, 회수 7,203건. OP별로 세 정책의 행 순서와 주소를 동일하게 유지했다. |

## 3. 원본 기록에서 재생 입력 만들기

[지시 구성](src/기록/prompts_set.py) → [요청 연결 확인](src/기록/kvlink_check.py) → [파일 수명 변환](src/변환/ino_to_chunks.py) → [요청과 chunk 연결](src/변환/chunk_info.py) → [회수 시각 계산](src/시뮬/cachesim.py) → [재생 CSV 생성](src/변환/make_trace.py) 순으로 처리한다.

아래는 **원본 기록이 있는 환경**에서의 처리 예다. `RUN`은 Proxy 요청 기록, `proxy/index.jsonl`, `vllm.log`, `ino.csv` 등이 있는 수집 폴더다. `OUT`에는 빈 작업 폴더를 지정한다. 공개한 두 집계 CSV로 원본 trace를 만들 수는 없다.

```bash
python3 src/변환/chunk_info.py "$RUN" "$OUT/chunks-info.csv"
python3 src/시뮬/cachesim.py "$RUN" "$OUT/chunks-info.csv" kvt-lru "$OUT/evicted.csv"
python3 src/변환/make_trace.py "$OUT/evicted.csv" "$OUT/trace.csv" --dev-gib 64
python3 src/라벨/label.py "$OUT/trace.csv" "$OUT/oracle-k4.csv" --k 4 --method equal
```

`kvt-lru`는 종료된 세션의 chunk를 먼저 회수하고 후보가 없으면 LRU를 적용한다. `make_trace.py`는 파일 생성과 회수를 시각순으로 정렬하고 빈 주소를 재사용한다. `label.py`의 마지막 명령은 추가 실험의 Oracle RUH 4를 만든다.

| 배치 기준 | 재생기에 전달할 CSV 열 | W 행에서 RUH를 결정하는 규칙 |
| --- | --- | --- |
| No hint | `ruh_nohint` | 모든 쓰기를 0으로 지정한다. |
| Server Hint | `ruh_body` | `pos = hit // 256 + k`로 위치를 추정한다. `k`는 같은 요청에서 0부터 센 쓰기 완료 순번이다. `(pos + 1) × 256`이 system prompt와 tool 정의의 끝을 넘지 않으면 0, 나머지는 1이다. |
| Agent Hint | `ruh_sub2` | 쓰기를 만든 요청에 `x-parent-session-id`가 없으면 0, 있으면 1이다. |
| Oracle RUH 4 | `ruh_oracle` | 회수된 chunk를 수명순으로 세 그룹에 나누고 끝까지 남은 chunk에는 3을 할당한다. |

[role_info.py](src/라벨/role_info.py)는 Qwen3-1.7B의 tokenizer와 chat template으로 prompt 경계를 구한다. 이 과정은 로컬 모델 파일과 Transformers가 필요하다. [eta2.py](src/라벨/eta2.py)에서 확인할 수 있는 두 Hint의 열 이름은 각각 `hint-k2.csv`의 `ruh_body`와 `agent-k4.csv`의 `ruh_sub2`다. 두 열을 최종 입력에 결합한 서버 측 전체 코드와 원본 trace는 이 저장소에 포함하지 않았다. 위 명령만 실행하면 No hint와 Oracle 입력까지 만들 수 있다.

## 4. WARP에서 정책별 재생

**시험용 VM 전용**  실제 재생은 지정한 범위에 데이터를 쓰고 삭제한다. 일반 PC, 물리 NVMe SSD 또는 운영 장치에서 실행하면 데이터를 잃을 수 있다. 일반 PC에서는 1절의 `--dry-run`만 사용한다.

WARP guest 안에서 `hostname`, `lsblk`, `nvme list`로 대상과 용량을 확인한다. `replay.py`는 호스트명 `fvm`, 마운트 여부와 주소 범위를 검사한다. 이 검사만으로는 시험 장치인지 판별할 수 없다. `--ng`와 `--blk`는 동일한 시험용 namespace를 가리키는 NVMe 문자 장치와 블록 장치다. 지정한 장치에 다른 용도의 데이터가 없어야 한다.

다음은 실험 당시 재생기의 **명령 형식**이다. 입력과 출력 경로는 설명용 변수다. VM에 복사한 재생기와 해당 정책의 열이 있는 trace가 필요하다. VM을 새로 시작할 때마다 정책과 OP에 따라 출력 파일을 구분한다. 재생 전 `--dry-run`으로 명령 수와 RUH를 먼저 확인한다.

```bash
sudo python3 replay.py "${TRACE:?}" --col "${COL:?}" \
  --ng "${NG:?}" --blk "${BLK:?}" --piece-kib 512 --poll-gib 1 \
  --out "${STATS:?}" > "${LOG:?}" 2>&1
```

- **행 순서**  재생기는 CSV 순서대로 명령을 하나씩 보낸다. `t_ns`를 보고 원래 요청 간격을 기다리지는 않는다. 수집 시간 88분과 재생 소요 시간은 구분한다.
- **W 행**  시작 바이트는 `lba_start × 4096`이다. 한 chunk를 512 KiB씩 나눠 `nvme write`로 보낸다. 데이터는 0으로 채운 버퍼를 사용한다. `--dir-type=2`와 `--dir-spec=RUH 번호`로 배치할 경로를 지정한다.
- **T 행**  `blkdiscard`로 해당 주소 범위를 더 이상 사용하지 않음을 알린다. W와 T 이외의 값이 없는지 먼저 확인한다. 주 비교의 쓰기 9,470건은 28 MiB chunk 단위이며 NVMe Write 명령 수와 다르다.

## 5. 종료 로그에서 보고서 수치 확인

`nvme fdp stats`로 재생 직전과 직후의 카운터를 읽는다. 아래 Δ는 종료값에서 시작값을 뺀 값이다. 로그 마지막의 `HBMW`, `MBMW`, `MBE`는 재생기가 이미 시작값을 뺀 증가량이다.

| 지표 | 계산식 | 해석 |
| --- | --- | --- |
| WAF | ΔMBMW / ΔHBMW | host 쓰기량 대비 SSD 내부 쓰기량 |
| GC 복사량(GiB) | (ΔMBMW − ΔHBMW) / 2³⁰ | host 쓰기를 초과한 내부 쓰기량으로 추정 |
| GC 횟수 | ΔMBE / RU 크기(byte) | 지운 용량으로 환산한 RU 수 |
| Agent Hint 감소율(%) | (Server Hint − Agent Hint) / Server Hint × 100 | 동일 OP에서 RUH를 두 개씩 사용한 정책끼리 비교 |

**전체 결과는 종료 로그로 확인한다.** `stats.csv`는 직전 측정 이후 host 쓰기가 1 GiB 이상 누적된 지점마다 기록한다. 마지막 측정 뒤의 명령은 CSV에 빠질 수 있다. `interval_waf`는 각 구간의 값이다. 보고서의 WAF는 전체 카운터 증가량의 비율이다.

64 GiB·32세션·OP 7%에서 Server Hint와 Agent Hint의 WAF는 각각 1.629와 1.445였다. 표시된 값으로 감소율을 점검하면 약 11.3%다. 보고서의 감소율은 반올림 전 측정값을 기준으로 한다.

## 해석 범위

세 정책의 직접 비교는 64 GiB·32세션 trace 한 개에 한정했다. 여섯 trace 전체에서는 No hint와 Oracle RUH 4를 비교했다. 실제 FDP SSD의 쓰기 성능이나 수명, 추론 응답 시간은 이 실험에서 측정하지 않았다. 요청 본문, 세션 식별자, 원본 재생 입력과 서버 전용 도구를 제외했으므로 공개 자료로 확인할 수 있는 범위는 구성 요소 테스트, 명령 생성과 집계 결과 대조다.
