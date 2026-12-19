# 진행 현황

## v1.1.0 (2026-12-19)

- [로컬 의사결정 모델 선택](DECISION_DESIGN.md)을 추가했다. Ollama와 llama.cpp의 로컬 모델, 확인된 LM Studio 및 명시한 vLLM 모델을 사용할 수 있다. 기존 Jev·GPT Decisions 자동 경로는 유지한다.
- `discover`는 메타데이터만 확인한다. `verify` 또는 첫 `evaluate`가 세 문항의 합성 검증으로 실행 가능 여부를 확인한다. 일반 언어 모델의 구조화 출력은 별도 허용이 있어야 선택한다.
- 입력 크기, 새로 로드할 Ollama 모델 크기, 검증 횟수와 로컬 재전송을 제한한다. LM Link 중계 가능성이 있는 경우 로컬 전용 확인 없이는 조회하지 않는다.
- `setup`이 검증용 인자를 제공할 때 초 단위로 기록되는 Orca 시작 시각과 사전 관찰의 순서를 보존한다.
- [사용법](../skills/orca-team/references/decision.md)과 [검증 결과](VALIDATION.md)에서 실제 모델과 모의 서버 시험을 구분한다.

## v1.0.0 (2026-12-19)

- 선택적 설치와 드라이런, 공유 경로 소유권, 이전 manifest 이전, 변경 충돌과 중단 복구를 지원한다.
- 도구별 사전 관찰과 실행 영수증을 대조한다. 모델 목록 조회 실패·모델 부재·검증 만료·한도 보호를 구분한다.
- 사용량 갱신 순서를 보존하고 확인된 보호 한도를 유지한다. 보조 판단의 제공자 전환은 일시 오류에만 허용한다.
- macOS에서 Claude·agy·OMP가 독립 작업 공간에서 구현했다. 세션 회수와 임시 작업 공간 제거를 확인했다.
- [검증 결과](VALIDATION.md)와 [남은 실증](PLAN.md)을 구분한다.

## 2026-11-05 Entire 선택형 연동

초기 훅 설치 시험 이후 별도 브랜치에서 Windows 단일 Codex 세션 수집과 회수 뒤 재조회를 확인했다. [실증 요약](entire-live-validation.md)을 참고한다.

## 2026-11-05: 조정자 컨텍스트 관리

완료: Run별 체크포인트·복원 지침과 템플릿, 작업자 보고 및 정리 절차 연결, 설치 생명주기 테스트. 로컬 테스트 57개·스킬 형식 검사 통과, 아스트라 독립 복원 시나리오 검토 및 지적사항 반영, Windows 네 에이전트 설치본 48개 관리 파일 갱신. 실제 장기 Run의 압축·재연결은 미검증이며 자동 세션 교체·소유권 이전은 범위 밖이다. 상세 근거는 [검증 결과](VALIDATION.md)를 따른다.

2026-10-30

| 단계 | 상태 | 근거 |
|---|---|---|
| 독립 저장소·Orca 등록 | 완료 | orca-orchestration-kit |
| 공통 스킬·Jev 실행기 | 완료 | 세 에이전트 개인 경로에 15개 관리 파일 설치 |
| 설치·갱신·제거·진단 | 완료 | 표준 라이브러리 Python CLI |
| 자동 검증 | 완료 | unittest 7개 통과 |
| AGY·Codex 작업자 검증 | 완료 | 실제 worker_done 성공, 회수 완료 |
| Claude 작업자 검증 | 완료 | claude-setup 후 run_434cabb4a423에서 worker_done 성공, 회수 완료 |
| Claude 조정자 검증 | 완료 | Claude Code 세션이 같은 Run을 생성·대기·회수 |
| AGY 조정자 역할 검증 | 미검증 | Codex·Claude 조정자만 검증 |
| Windows/Linux/WSL 실제 실행 | 미검증 | OS 선택 모의 테스트, CI 매트릭스 제공 |
| Jev 실제 API 호출 | 미검증 | 인증 존재 확인; 실제 평가 요청 없음 |

다음 작업: 다른 OS에서는 설치·doctor·테스트를 실행하고 결과를 VALIDATION.md에 추가한다.

변경 결정: Windows에서는 기존 POSIX 자격 증명 파일 구현을 억지로 재사용하지 않고 TYPESAFE_API_KEY를 사용한다. 모델 자동 목록 수집은 도구마다 지원이 달라 공통 CLI에 추측 구현하지 않고 스킬의 공식 도움말 기반 사전 점검으로 처리한다.

변경 결정(Claude): 사용자가 bypass 유지를 선택했다. kit은 Claude 설정을 명시 명령 `claude-setup`으로만 바꾸고 Orca 앱 설정은 읽기만 한다.

## 모델 라우팅 확장 (2026-10-30)
진행 중: 프로필별 agent/model/effort, 검증 근거, 한 번 상향 제한, 테스트 및 실제 검증.

## 모델·effort 라우팅 구현 결과 (2026-10-30)
완료: route JSON CLI, 4개 기본 프로필, 로컬 재정의, 검증된 조합만 자동 배정, effort 인코딩 구분, 한 번 상향·high 제한, 명시 선택 대체 금지. 기존 설정과 Claude readiness 기능 보존.

자동 테스트 12개 통과. 스킬 형식 검사 통과. 세 도구 설치 경로에 21개 관리 파일 갱신.
실제 검증 Run: run_9a76019419ed. light(ctx_d2e183bace44), standard(ctx_5907b11961a3), deep(ctx_9c2324619844), review(ctx_389d5ef9c02d) 모두 launch.effective 일치 및 worker_done succeeded 확인 후 회수.
로컬 model-evidence.json에 근거를 등록했으며 다른 컴퓨터로 동기화하지 않는다.

한계: 검증은 작은 읽기 작업이며 모델 성능·비용 비교가 아니다. Claude 전용 모델 프로필은 이번 기본 매핑에 포함하지 않았으며 로컬 profiles로 추가 후 검증할 수 있다. Jev는 기존 분류 보조 지침을 사용하며 이번에 API 평가를 호출하지 않았다. 상향 횟수의 이전 route JSON 및 Dispatch 종료 확인은 조정자가 관리한다. 임의 JSON 변조를 막는 별도 서버 스케줄러는 아니다. 모델 목록 자동 수집은 구현하지 않았으며 공식 CLI/로컬 캐시 조회와 실제 실행으로 확인한다. OS별 실제 실행 범위는 기존 기록을 따른다.

## 공개 전환 준비 (2026-10-30)

완료: 원본 이력 로컬 백업, 개인 경로의 과거 이력 일반화, 작성자 이메일 유지, MIT 및 코드 출처 안내 추가. 후속 실행 결과는 GitHub visibility와 CI에서 확인한다.

공개 전환 완료: GitHub API에서 visibility=public, private=false, license=MIT 확인. 공개 준비 커밋 71aac08의 CI 6개 작업(macOS/Linux/Windows, Python 3.9/3.13)이 모두 성공했다. 과거 커밋으로 연결되던 Actions 기록 4건은 삭제했다. 로컬 저장소 및 설치된 스킬도 정리된 이력으로 동기화했다.

개인 경로는 현재 main과 그 이력에서 제거했지만, GitHub가 참조되지 않는 옛 커밋 객체를 보관하는 동안에는 정확한 옛 SHA로 조회될 가능성이 있다. 서버 객체의 즉시 완전 삭제를 주장하지 않는다. 발견된 경로에는 인증정보가 포함되지 않았다.

## 초보자 시작 흐름 개선
진행 중: setup 진단, verify-profile 근거 등록, 세 도구별 시작 가이드와 README 재구성.

## Onboarding implementation completed (2026-10-30)

- Implemented setup and verify-profile, refreshed README, and added a getting-started guide for all three agents.
- 18 automated tests passed; skill validation and documentation link/JSON/code-fence checks passed.
- Real setup checks passed for Codex, Claude and AGY on macOS. Claude has no bundled model profile and receives configuration guidance.
- New Run run_3cc1edcbace3: Codex standard ctx_072b823518f8 and AGY light ctx_49dc417778ec succeeded. verify-profile registered live Orca evidence; repeated registration returned changed=false without extending completion time. Both workers were released.
- Installed skill copies were updated. New Claude model verification and other-OS agent execution remain untested in this change.
- setup writes only local observation metadata; it does not install external tools, log in, change permissions, or launch workers. Binary identity is checked using paths, size, timestamps and the pre-launch observation, not cryptographic attestation.

## Quota-aware routing
Completed: Codex read-only quota adapter, manual observations, reserve policy, tests and documentation.

## Quota-aware routing implementation (2026-10-30)

Implemented Codex read-only App Server quota refresh, manual observations, local account-scoped storage, five-minute expiry, reserve thresholds and quality-approved alternatives. Current real response supplied a weekly window; no five-hour window was inferred. No account identifiers or quota numbers are committed. Claude/AGY automatic collection remains unsupported. Cross-profile alternatives are opt-in configuration, not an inferred model performance ranking.

Quota validation: 25 automated tests and skill validation passed. Codex account/rateLimits/read succeeded without inference work; missing time windows were not inferred. Local alternatives were configured, and installed skill copies were updated. Claude/AGY quota automation and precise usage reservations remain outside this implementation.

## Claude/AGY quota via Orca (2026-10-30)

Claude and AGY quota are now refreshed from Orca's official `account list --json` rateLimits (one call for both), using Orca's updatedAt as the observation time so the five-minute expiry reflects real freshness. `usage refresh` without --agent refreshes Codex, Claude and AGY independently. Default AGY profiles declare quota_groups (light: Gemini Models; review: Gemini Models + Gemini 4 Argon). Not used: Claude statusLine (owned by Orca), `agy -p /usage` (no account identity), undocumented local caches.

## CANDIDATES-001 (2026-11-02)
in_progress: 작업별 승인 후보 조회·선택, Claude 프로필과 구독 보호 정책 구현. 기존 실행 작업은 유지. 다음: 자동 검사, Claude 읽기 전용 검증, 설치 스킬 갱신.

2026-11-02 checkpoint: 후보 조회·선택과 Claude 프로필 구현, 격리 사본 unittest 34개 통과. 실제 Claude 검증과 설치본 갱신 진행 중.

2026-11-02 checkpoint: 후보 조회·선택과 Claude 프로필 구현, 격리 사본 unittest 34개 통과. 실제 Claude 검증과 설치본 갱신 진행 중.

## CANDIDATES-001 완료 (2026-11-02)

현재: done. 작업별 승인 후보 조회와 조정자 선택을 공통 키트 및 세 에이전트 설치본에 반영했다. 고정 역할·균등 배분 없이 작업 적합성, 독립 리뷰와 확인된 구독 잔여량을 고려한다.
검증: unittest 35개, 스킬 검증, diff 검사, Claude 읽기 전용 Dispatch 성공·검증 등록·보고 처리·회수, 설치 관리 파일 24개 및 세 설치본의 소스 일치 확인.
다음: 이후 배정 직전 usage refresh → --candidates 조회 → --select-profile/--selection-reason 선택. Claude 사용량은 이번 공식 조회에서 unknown이므로 여유로 간주하지 않는다. 실행 중이던 다른 Run은 변경하지 않았다. 실제 타 OS 실행과 모델 품질 비교는 이번 검증 범위에 포함하지 않는다.

## CLAUDE-MODELS-001 완료 (2026-11-02)

현재: done. Claude 후보가 sonnet 하나로 고정되던 문제를 수정해 sonnet·opus·fable 모델별 프로필을 후보로 두고, 계정별 Fable 가용성과 조정자 effort 선택을 지원한다.
다음: 필요 시 `setup --agent claude` 후 claude-opus(및 Fable 제공 계정에서 claude-fable) 읽기 전용 검증 Dispatch와 `verify-profile` 등록. 다른 effort도 쓰려면 같은 방식으로 `--effort`를 붙여 검증한다.

## AGY-MODELS-001 완료 (2026-11-02)

현재: done. AGY(Antigravity)를 단일/역할형 프로필(`light`, `review`)에서 모델별 프로필(`gemini-flash`, `gemini-argon`, `agy-claude-sonnet`, `agy-claude-opus`, `agy-gpt-oss`)로 확장하고, flag effort 지원 및 작업별 후보(candidates) 전면 배치 완료. Orca 공식 집계의 3대 쿼터 그룹(`Gemini Models`, `Gemini 4 Argon`, `Claude and GPT models`)과 연동하여 특정 모델 한도 소진 시 유연한 우회 및 크로스 검증을 지원한다.
검증: unittest 41개 통과, agy CLI 실제 실행 검증(gemini-3.8-flash, gemini-4-argon, claude-sonnet-5-5, claude-opus-5-5, gpt-oss-120b), 쿼터 그룹 격리 및 effort 선택 검증 완료.

## GROK-MODELS-001 (2026-11-02)

현재: 소스에 Grok 후보 grok-4.5·grok-4.6·grok-4.7을 추가했다. 기본 route와 작업자 상한은 유지한다. 사용량은 Orca `rateLimits.grok`의 보고된 창만 그룹 `grok`로 기록한다. xhigh와 CLI 전용 모델 id는 기본 선택에 넣지 않는다.
검증: unittest 44개 통과. 읽기 전용 Dispatch, verify-profile, 설치본 `kit.py update`는 포함하지 않는다.

## OPENCODE-PI-001 (2026-11-14)

현재: 소스에 Orca 작업자 id `opencode`와 `pi` 지원을 추가했다. 두 도구는 계정별 모델 차이 때문에 기본 routing.json 프로필을 두지 않고 로컬 `profiles`/`candidates`로 승인한다. OpenCode는 effort 없이(`effort_mode: "none"`), Pi는 flag effort(`--thinking`)로 검증한다. 스킬 설치 경로와 doctor/setup/usage 처리도 확장했다.
검증: `TMPDIR=/private/tmp python3 -m unittest discover -s tests` 63개 통과. 로컬 4개 기존 설치본을 백업한 뒤 6개 경로에 재설치했고, 원격 추가 references를 반영한 뒤 manifest 78개가 일치한다. 실제 OpenCode/Pi Dispatch 검증은 아직 수행하지 않았다.
다음: `setup --agent opencode|pi` 후 실제 모델을 확인해 로컬 프로필을 추가하고, 작은 읽기 전용 Dispatch 성공 시 `verify-profile`로 등록한다. 설치본은 이미 갱신했다.

## OMP-001 (2026-11-14)

현재: 소스에 Orca 작업자 id `omp` 지원을 추가했다. OMP는 계정별 모델 차이 때문에 기본 routing.json 프로필을 두지 않고 로컬 `profiles`/`candidates`로 승인한다. effort는 flag만 허용하고 `--effort`가 OMP `--thinking`으로 전달되며, 스킬은 OMP가 읽는 `~/.agents/skills`에 설치한다. usage는 자동 집계가 없어 unknown으로 둔다.
검증: `TMPDIR=/private/tmp python3 -m unittest discover -s tests` 65개 통과. `kit.py doctor`, `setup --agent omp`, `usage refresh --agent omp`, `kit.py install`(managed_files 91, removed_files 0)로 일곱 설치 경로와 OMP 스킬 인식을 확인했다. 실제 OMP Dispatch 검증은 OMP-LIVE-001에서 `omp-haiku`로 수행했다.
다음: `setup --agent omp` 후 `omp models`로 실제 모델 selector를 확인해 로컬 프로필을 추가하고, 작은 읽기 전용 Dispatch 성공 시 `verify-profile`로 등록한다.
