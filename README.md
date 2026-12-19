# Orca Orchestration Kit

[Orca](https://www.onorca.dev/)에서 여러 코딩 에이전트에게 구현과 검토를 맡길 때 쓰는 한국어 스킬 **orca-team**입니다. 조정자가 도구별 모델 검증과 잔여 한도를 확인하고 작업을 배정합니다. 결과를 대조한 후에는 이번 작업에서 만든 세션과 전용 작업 공간을 정리합니다.

> “업데이트 포인트를 검토해줘”라고 하면 현재 에이전트가 검토합니다.
>
> “Claude, agy, OMP에서도 같이 검토해줘”라고 하면 세 도구가 같은 변경을 독립적으로 검토합니다. 사용할 수 없는 도구는 이유를 밝히고 남은 작업을 진행합니다.

## 처음 시작하기

Git, Python 3.9 이상, [Orca 앱과 CLI](https://www.onorca.dev/docs/install), 사용할 에이전트 CLI와 로그인이 필요합니다. 키트는 Python 표준 라이브러리만 사용합니다. [첫 실행 안내](docs/GETTING_STARTED.md)에서 도구별 준비와 모델 검증을 확인하세요.

```sh
git clone https://github.com/HashCitrine/orca-orchestration-kit.git
cd orca-orchestration-kit
python3 kit.py install --agent codex --dry-run
python3 kit.py install --agent codex
python3 kit.py doctor
python3 kit.py models refresh --agent codex
python3 kit.py setup --agent codex --json
```

Windows PowerShell에서는 `python3` 자리에 `py -3`를 사용하세요. `--agent`를 반복하면 여러 도구를 고를 수 있습니다. `install`에서 생략하면 7개 도구에 설치합니다. 외부 CLI 설치와 로그인은 각 도구에서 따로 진행합니다.

이제 대상 프로젝트를 Orca에서 열고 새 대화에서 요청하세요.

> orca-team 스킬로 Codex 첫 실행을 준비해줘. 검증이 필요하면 읽기 전용 시험 후 성공한 작업을 등록하고 세션을 회수해줘. 검증이 끝나면 이 프로젝트의 테스트 실행 방법을 정리해줘.

## 도구와 모델 선택

| 도구 | 첫 설정 |
|---|---|
| Codex · Claude · agy · Grok | 내장 프로필부터 확인합니다. 계정에 보이는 모델과 effort를 대조하고 필요한 조합만 검증합니다. |
| OpenCode · Pi · OMP | 실제 CLI 목록에 있는 selector로 로컬 프로필을 만들고 작업별 후보에 추가합니다. [설정 예시](docs/ROUTING.md)를 참고하세요. |

```sh
python3 kit.py usage refresh --agent claude --json
python3 kit.py route --task-type review --candidates --implementation-agent codex
python3 kit.py route --task-type review --agent claude
```

`route`는 로컬 기록을 조회합니다. 작업자를 시작하지 않습니다. `ready`이면 해당 조합의 실행 인자를 반환합니다. `blocked`이면 목록 불일치, 실행 검증 만료, 보호 한도 등 원인을 먼저 확인하세요. 기본 모델이 현재 목록에서 사라졌을 때 자동 경로는 해당 작업에 승인되고 검증된 후보를 사용합니다. 지정한 도구 또는 모델은 그대로 유지합니다.

[사용량 정책](docs/USAGE.md)의 기본 임계값은 절약 20%, 보호 5%입니다. 미확인이나 일부만 확인된 한도는 여유로 계산하지 않습니다. 로컬 설정은 `~/.config/orca-orchestration-kit/config.json`에 필요한 항목만 추가하세요. [설정 예시](config.example.json)를 기존 설정 위에 덮어쓰지 마세요.

## 설치본 업데이트와 제거

```sh
git pull --ff-only
python3 kit.py update --dry-run
python3 kit.py update
python3 kit.py uninstall --agent omp --dry-run
```

`update`는 설치된 관리 대상만 갱신합니다. 삭제한 도구가 자동으로 다시 설치되지 않습니다. 누락 파일을 복원하려면 `update --agent <도구>`를 사용합니다. `uninstall --agent omp`는 OMP의 소유권만 제거합니다. 공유 파일은 마지막 소유자까지 제거할 때 삭제합니다. `uninstall`은 전체 관리 파일을 대상으로 합니다. 사용자 수정 파일이 있으면 변경 전에 중단합니다. 설정과 로그인은 유지합니다.

v1은 기존 해시 목록을 읽고 소유 도구가 포함된 새 형식으로 이전합니다. [업데이트·롤백 안내](docs/GETTING_STARTED.md#5-설정과-문제-해결)에서 백업과 중단 복구 절차를 확인하세요.

## 팀 운영과 선택 기능

- 조정자 외의 동시 인원을 지정할 수 있습니다. 인원을 생략한 팀 요청이면 2명에서 시작해 독립 작업과 자원에 맞게 조절합니다. `max_workers`가 양의 정수이면 로컬 상한입니다.
- [체크포인트](skills/orca-team/references/context-management.md)에 실행, 통합, 검증과 [정리](skills/orca-team/references/cleanup.md) 상태를 기록합니다. 공유 작업 공간과 기존 사용자 터미널은 보존합니다. 작업자와 전용 공간을 남기고 싶으면 요청에 명시하세요.
- [보조 판단](skills/orca-team/references/decision.md)은 선택 사항입니다. 기존 Jev·GPT Decisions 설정은 그대로 작동합니다. `none`은 판단을 끕니다. `auto-local`을 선택하면 Ollama·llama.cpp와 조건을 갖춘 LM Studio·vLLM에서 전용 모델을 찾습니다. 실패 시 클라우드로 전환하지 않습니다.
- [Entire](skills/orca-team/references/entire.md)는 저장소별 선택 사항입니다. 키트 설치로 훅을 변경하지 않습니다. [Windows 단일 Codex 세션 실증](docs/entire-live-validation.md)의 범위를 확인하세요.

### 로컬 의사결정 모델 찾기

```sh
python3 skills/orca-team/scripts/decision.py status
python3 skills/orca-team/scripts/decision.py discover
```

`status`는 오프라인으로 동작합니다. `discover`는 로컬 모델 목록만 읽습니다. `verify --provider auto-local`은 선택된 모델을 공개 예문으로 시험합니다. `evaluate --provider auto-local --input request.json`은 필요할 때 이 검증을 먼저 합니다. 로컬 연산이 발생할 수 있습니다. [설정과 입력 예시](skills/orca-team/references/decision.md)에서 지원 조건과 일반 모델의 별도 허용 방법을 확인하세요.

## 검증과 기여

```sh
python3 -B -m unittest discover -s tests -v
```

저장소의 `kit.py`와 `usage.py`는 [설치용 원본](skills/orca-team/scripts)을 불러오는 진입점입니다. 테스트는 임시 홈과 모의 응답을 사용합니다. [검증 결과](docs/VALIDATION.md) · [진행 현황](docs/PROGRESS.md) · [후속 계획](docs/PLAN.md) · [설계 결정](docs/DECISIONS.md) · [코드 출처](docs/PROVENANCE.md) · [MIT 라이선스](LICENSE)
