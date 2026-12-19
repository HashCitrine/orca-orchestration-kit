---
name: orca-team
description: Use Orca to coordinate coding agents only when the user explicitly requests a team, orchestration or parallel independent reviews. Supports Codex, Claude, agy, Grok, OpenCode, Pi and OMP. For ordinary requests, suggest team work only when useful and wait for an explicit request.
metadata:
  version: "1.1.0"
---

# Orca 팀 작업

시작한 에이전트가 조정자다. 사용자에게 한국어로 보고한다. 현재 요청, 로컬 설정, 이 정책, 도구 기본값 순으로 적용한다. 작은 일은 직접 처리한다.

- “업데이트 포인트를 검토해줘”만으로 작업자를 실행하지 않는다.
- “Claude, agy, OMP에서도 같이 검토해줘”라면 세 도구에 독립 검토를 맡긴다. 검증 작업은 검토 인원에 포함하지 않는다. 요청한 도구가 막히면 다른 도구로 바꾸지 말고 원인과 진행 가능한 범위를 알린다.
- 인원을 지정하지 않은 팀 작업은 2명에서 시작해 독립 작업, 충돌 가능성, 자원과 잔여 한도로 조절한다. 조정자는 인원에서 제외한다. `max_workers`가 양의 정수이면 로컬 동시 실행 상한이고 생략 또는 null이면 자동이다. 명시 인원을 우선하되 실행 환경의 제약을 지킨다. 인원과 이유를 설명한다. 줄일 때는 새 배정을 줄인다.

## 시작 전

1. 스킬 디렉터리에서 `python3 scripts/kit.py doctor`를 실행한다. Windows에서는 `py -3`를 사용한다. Orca 연결과 `runtime.coordinator_terminal`을 따로 확인한다. `bound`여도 선택한 작업 공간과 절대 경로를 대조한다. CLI 설치만으로 인증을 판단하지 않는다.
2. `ORCA_CLI_COMMAND`, `ORCA_DEV_REPO_ROOT`, OS 순으로 결정한 CLI에서 `skills get orchestration`과 `skills get orca-cli`를 읽는다. Linux 일반 셸 기본값은 `orca-ide`다. 배치, 메시지 수신, 복구는 현재 런타임 가이드를 따른다. 실패해도 실행 환경을 임의로 바꾸지 않는다.
3. [라우팅과 검증](references/routing.md)을 읽는다. 처음이거나 모델 구성이 바뀌면 `models refresh --agent <도구>`와 `setup --agent <도구> --json`으로 지원 목록, 도구별 실행 검증, 한도와 다음 행동을 확인한다. Claude의 `needs_claude_setup`은 사용자만 해결한다. 권한 확인 화면을 대신 수락하거나 설정을 바꾸지 않는다.
4. Run 생성 후 첫 배정 전에 [체크포인트와 복원](references/context-management.md)에 따라 조정자 공간에 기록을 만든다. 사용자가 Entire 연동을 선택한 저장소에서만 [Entire 보존 절차](references/entire.md)를 적용한다. 설치·업데이트로 훅을 바꾸지 않는다.

## 작업자 배정

- **배정 직전마다** `python3 scripts/kit.py usage refresh --agent <도구> --json`을 실행한다. 대체 후보의 한도도 갱신하고 최종 경로를 다시 확인한다. 기본 잔여 20% 이하에서는 별도 한도의 여유가 확인된 승인 후보를 우선한다. 5% 이하에서는 새 배정을 보류한다. `unknown`과 불완전한 창을 여유로 계산하지 않는다. 진행 중인 작업, 계정, 조정자 모델은 바꾸지 않는다.
- `route --task-type <유형> --candidates`로 비교한다. 사용자 지정은 `--agent`, `--profile`, `--model`, `--effort`로 보존한다. 조정자가 고를 때는 `--select-profile`과 `--selection-reason`을 사용한다. 검토에서는 `--implementation-agent`와 확인한 모델·공급자 정보를 전달한다. 선택 이유, `usage`, `usage_reason`, 미확인 사항과 중복을 설명한다.
- 일반 작업은 `status=ready`의 `launch_args`만 전달한다. 예외는 `setup` 이후 `bootstrap_args`로 실행하는 작은 읽기 전용 검증 한 건이다. 성공한 Dispatch를 `verify-profile`로 등록하고 메시지 처리·회수까지 마친다. 검증 JSON을 직접 작성하지 않는다. 한도 보호는 재검증 사유가 아니다.
- 자동 effort 상한은 high다. 지원 여부, 목록 노출, 실제 검증, 작업 적합성을 구분한다. 품질 실패로 상향하려면 기존 Dispatch의 종료를 확인하고 이전 경로를 보존한다. 작업당 한 번만 허용한다. 모델 변경 시 새 작업자를 쓴다. 계정 전환이나 크레딧 구매를 자동화하지 않는다.

## 실행과 정리

1. [작업 명세](references/task-template.md)에 절대 경로, 산출물, 제약, 수정 소유권, 검증 기준과 실행 위치를 적는다. 동시 쓰기는 별도 Orca 워크트리로 격리한다. Git이 없으면 쓰기를 직렬화한다. 미커밋 변경은 자동 전달되지 않는다.
2. `--worktree current`는 조정자 터미널이 속한 공간이다. 시작 영수증의 작업 공간과 `launch.effective`를 확인한다. 모델 별칭과 실제 관측값을 구분한다. 작업자는 주입된 Task·Dispatch와 ask/reply 절차를 따르고 하위 작업자를 만들지 않는다.
3. 작업자는 결과와 검증 근거, 산출물의 절대 경로를 보고하고 `worker_done` 후 턴을 끝낸다. 자기 세션이나 워크트리를 제거하지 않는다. 조정자는 완료 메시지를 현재 계약에 따라 처리하고 필요한 경우에만 ack한다. 무응답을 실패로 판단하지 않는다. 재시도 전에 종료와 기존 효과를 대조한다.
4. 결과를 실제 변경·테스트와 대조하고 통합·보존한다. [정리 절차](references/cleanup.md)에 따라 세션 회수를 확인한 뒤 이번에 만든 전용 임시 워크트리만 정리한다. 공유 공간·사용자 세션·보존 요청·종료 미확인 대상을 유지한다. 산출물, 미해결 사항, 회수와 제거 결과를 따로 보고한다.

결정과 메시지 처리 후, 배정·통합·정리 전후, 대기·턴 종료 전에 체크포인트를 갱신한다. 압축·중단 후에는 절대 경로, 호스트, Run ID를 복원하고 현재 Orca·Git 상태와 대조한다. 소유권과 수신 연결이 불확실한 새 세션은 읽기 전용으로 확인한다. 저장한 계획만 보고 재실행하지 않는다.

## 선택형 보조 판단

필요할 때만 [보조 판단 안내](references/decision.md)를 읽고 `python3 scripts/decision.py status`로 설정을 확인한다. 실제 호출 전에 목적, 최소 발췌, 제공자와 전환 가능성을 알린다. 비밀·사용량·인증 정보를 보내지 않는다.

- 기존 `auto`와 `auto-openai`는 일시적인 연결·서버·요청 제한 오류에만 설정된 다른 제공자로 한 번 전환한다. 거절이나 인증·입력 오류는 재전송하지 않는다. `none`을 존중한다.
- 로컬 판단을 허용한 환경에서는 `python3 scripts/decision.py discover`로 후보와 검증 상태를 확인한다. `auto-local`은 현재 목록을 대조하고 필요할 때 합성 문항으로 먼저 검사한다. 일반 모델의 구조화 출력은 사용자 허용이 필요하다. LM Link 등 원격 중계를 확인하고 로컬 전용 확인 설정을 임의로 켜지 않는다.
- 로컬 판단이 실패하면 재전송 없이 조정자가 계속한다. 검증은 정확도를 보장하지 않는다. 보조 판단으로 권한이나 완료 여부를 결정하지 않는다.
