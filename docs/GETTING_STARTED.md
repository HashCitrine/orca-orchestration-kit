# 처음 시작하기

목표는 **익숙한 에이전트 하나로 작은 읽기 작업을 성공시키는 것**입니다. 그 뒤 다른 도구와 모델을 추가하면 됩니다. 아래의 “일반 터미널”은 macOS Terminal, Linux 터미널 또는 Windows PowerShell을 뜻합니다.

## 1. 기본 도구와 로그인을 준비하세요

아래 공식 안내에서 운영체제에 맞는 설치 방법을 선택하세요. 설치 명령은 공급자 업데이트에 따라 달라질 수 있습니다.

| 도구 | 설치·로그인 안내 | 일반 터미널에서 확인 |
|---|---|---|
| Git | https://git-scm.com/downloads | `git --version` |
| Python 3.9+ | https://www.python.org/downloads/ | `python3 --version` / Windows: `py -3 --version` |
| Orca | https://www.onorca.dev/docs/install | `orca status --json` / Linux 기본: `orca-ide status --json` |
| Codex CLI | https://learn.chatgpt.com/docs/codex/cli | `codex --help`, `codex`를 실행하고 로그인 |
| Claude Code | https://code.claude.com/docs/en/quickstart | `claude --help`, `claude`를 실행하고 로그인 |
| AGY CLI | https://antigravity.google/docs/getting-started?tab=cli | `agy --help`, `agy`를 실행하고 로그인 |
| Grok CLI | 설치된 CLI의 안내에 따라 로그인 | `grok --help` |
| OpenCode CLI | `opencode --help`의 공식 안내 | `opencode --help`, `opencode auth login`으로 로그인 |
| Pi CLI | `pi --help`의 공식 안내 | `pi --help`, `pi auth login <provider>`로 로그인 |
| OMP CLI | `omp --help`의 공식 안내 | `omp --help`, `omp login`으로 로그인 |

**확인할 점** 사용할 CLI가 실행되고 로그인 후 간단한 요청에 응답합니다. `--help` 성공만으로 로그인 완료를 판단하지 마세요. 모델 이용 가능 여부와 과금은 자신의 계정 조건을 확인하세요.

명령을 찾을 수 없다면 새 터미널을 열고 설치 위치가 PATH에 포함되어 있는지 확인합니다. macOS/Linux는 `command -v codex`처럼, PowerShell은 `Get-Command codex`처럼 확인할 수 있습니다. 설치 문제는 해당 도구의 공식 안내를 먼저 확인하세요.

Windows 네이티브와 WSL을 혼합하지 마세요. CLI·Python·인증·작업 폴더를 같은 실행 환경에 준비합니다. Orca 관리 환경에 `ORCA_CLI_COMMAND`가 제공되면 그 실행 파일을 사용합니다. Linux의 일반 터미널에서 `orca`는 다른 프로그램일 수 있으므로 기본적으로 `orca-ide`를 사용합니다.

## 2. Orca에서 프로젝트를 여세요

Orca 앱을 실행하고 **실제로 작업할 프로젝트 폴더**를 추가하세요. 키트 저장소는 스킬을 설치하는 장소이고, 작업 대상 프로젝트와 같을 필요는 없습니다.

공식 화면 안내: [Orca 설치](https://www.onorca.dev/docs/install)에서 연결되는 “Your first 3-agent session”을 참고하세요. 처음부터 작업자 세 명을 실행할 필요는 없습니다.

CLI로 등록하려면 일반 터미널에서 실제 프로젝트 경로로 바꿔 실행합니다.

```sh
orca repo add --path /absolute/path/to/your-project --json
```

Linux에서는 `orca`를 `orca-ide`로 바꾸고, Windows에서는 `--path "C:\work\your-project"`처럼 경로를 사용합니다. 프로젝트의 에이전트 탭에서 Claude·Codex·AGY·Grok·OpenCode·Pi·OMP 중 준비한 도구를 선택해 새 대화를 시작하세요. 앱 화면의 이름은 버전에 따라 달라질 수 있습니다.

**확인할 점** Orca에서 대상 프로젝트와 해당 에이전트 대화가 보이고, Orca CLI 상태 조회가 연결 성공을 반환합니다. 외부의 일반 CLI 대화가 자동으로 Orca 조정자로 등록된다고 가정하지 마세요.

## 3. 키트를 설치하고 환경을 확인하세요

일반 터미널에서 저장소를 받습니다. 아래 예시는 Codex와 Claude에만 설치합니다. Windows PowerShell에서 Python 명령은 `py -3`로 시작하세요.

```sh
git clone https://github.com/HashCitrine/orca-orchestration-kit.git
cd orca-orchestration-kit
python3 kit.py install --agent codex --agent claude --dry-run
python3 kit.py install --agent codex --agent claude
python3 kit.py doctor
python3 kit.py models refresh --agent codex
python3 kit.py setup --agent codex --json
```

`install`에서 `--agent`를 생략하면 7개 도구가 대상입니다. Grok은 `grok`으로 지정합니다. 설치된 스킬은 새 대화에서 읽습니다. 저장소 밖에서는 `python3 <설치된 orca-team 경로>/scripts/kit.py doctor`처럼 실행하세요. 설치와 갱신은 저장소 진입점에서 진행합니다.

`runtime.orca_connected`는 앱 연결, `runtime.coordinator_terminal`은 현재 터미널의 연결 상태입니다. 일반 셸에서 후자가 `unknown`이면 Orca에서 실제 작업 공간을 열고 확인합니다. 같은 디렉터리를 가리키는 작업 공간이 여러 개면 실제 터미널과 작업 공간 ID를 대조하세요.

## 4. 첫 모델을 검증하고 작업을 시작하세요

| 도구 | 준비 방법 |
|---|---|
| Codex · Claude · agy · Grok | `models refresh --agent <도구>`와 `setup --agent <도구> --json`을 실행합니다. 내장 프로필이 계정 목록에 있으면 해당 조합만 검증합니다. |
| OpenCode · Pi · OMP | [로컬 프로필 예시](ROUTING.md#opencodepiomp-로컬-프로필)에서 selector와 effort를 본인의 도구가 지원하는 값으로 교체한 뒤 확인합니다. |

`profile_details`에서 `status=ready`인 조합을 우선 사용합니다. `verified_efforts`는 기본 설정 외에 시험을 통과한 자동 선택 범위를 표시합니다. 도구마다 한 조합만 준비해도 시작할 수 있습니다.

> Orca에서 orca-team을 읽고 Codex로 읽기 전용 작업을 준비해줘. 사용량을 갱신하고 standard의 실행 검증이 필요하면 setup에서 받은 bootstrap_args로 파일 이름 하나만 확인해줘. 완료 영수증을 대조하고 verify-profile로 등록한 뒤 작업자를 회수해줘.

조정자는 [검증 절차](../skills/orca-team/references/routing.md#2-검증-기록-등록)를 따릅니다. `setup`과 `verify-profile`은 직접 작업자를 실행하지 않습니다. 성공한 뒤 아래 명령으로 선택 결과를 확인합니다.

```sh
python3 kit.py usage refresh --agent codex --json
python3 kit.py route --task-type implementation --agent codex
```

## 5. 설정과 문제 해결

설정은 `~/.config/orca-orchestration-kit/config.json`에 둡니다. [설정 예시](../config.example.json)에서 필요한 항목만 병합하세요. `doctor`의 `skill_roots`로 실제 설치 경로를 확인합니다. `skill_roots`는 도구별 절대 경로입니다. 시험용 `--home`을 별도 디렉터리로 지정하면 실제 설치 경로 환경 변수를 사용하지 않습니다. 이 옵션은 별도 계정을 만들거나 외부 CLI를 격리하지 않습니다.

| 진단 | 다음 행동 |
|---|---|
| `missing` 또는 `unsupported_effort`가 catalog에 표시됨 | 목록을 갱신하고 지원되는 승인 후보를 확인합니다. 사용자 지정 모델은 임의로 바꾸지 않습니다. |
| 검증이 `missing`, `expired`, `changed` 또는 `alias_changed` | 새 `setup` 관찰 이후 읽기 전용 시험을 합니다. 이전 영수증의 시간을 변경하지 마세요. |
| `protected`, `quota_unknown` | 해당 한도의 재설정 시각, 필수 그룹과 허용된 대안을 확인합니다. |
| 일부 창만 유효함 | `issues`, `missing_groups`와 확인된 제한을 함께 확인합니다. |
| 작업자가 조용하거나 이전 기록이 없음 | 기존 Dispatch의 종료 여부와 실제 변경을 먼저 대조합니다. 중복 실행하지 마세요. |

### Claude 권한 모드

`python3 kit.py doctor`의 `claude_worker`가 `needs_claude_setup`이면 Orca에 설정된 권한 우회 모드의 최초 확인이 필요할 수 있습니다. 권한 우회를 사용하기로 결정한 경우에만 `python3 kit.py claude-setup`을 실행합니다. 이 명령은 Claude 설정을 백업한 뒤 최초 확인 설정을 추가합니다. 권한 우회를 원하지 않으면 Orca의 Claude 실행 설정을 원하는 모드로 바꾸세요. setup/install/update는 권한 설정을 자동 변경하지 않습니다.

### 업데이트·제거

1. 이전 버전의 Git 커밋, `~/.config/orca-orchestration-kit/`과 관리 중인 스킬 디렉터리를 개인 백업에 보관하세요. 사용자 편집 파일은 별도로 비교합니다.
2. 저장소에서 `git pull --ff-only` 후 `python3 kit.py update --dry-run`을 실행합니다. `created`, `updated`, `removed`, `missing`, `skipped_agents`, `deferred`, `conflicts`를 확인합니다. 경로 설정이 바뀌어 기존 파일의 소유자를 확정할 수 없으면 `deferred`에 표시하고 보존합니다. 충돌이 있으면 변경 없이 종료 코드 1을 반환합니다.
3. `python3 kit.py update`로 설치된 관리 대상만 갱신합니다. 명시한 도구의 누락 파일까지 복원하려면 `python3 kit.py update --agent claude`처럼 실행합니다. 제거는 `uninstall --agent claude`입니다. 전체 제거는 `uninstall`입니다.
4. 일반적인 쓰기 실패 시 원상 복구를 시도합니다. 강제 종료로 manifest에 `next`가 남았다면 원인 해소 후 **같은 버전의 같은 명령**을 다시 실행하세요. 충돌이나 복구 오류가 남으면 수정 파일을 보관하고 잔여 기록을 비교합니다. manifest만 지우지 마세요.
5. 구버전 복귀 시 모든 쓰기 작업을 종료합니다. 새 설치본을 v1의 `uninstall --dry-run`으로 점검하고 대상에 한해 제거한 뒤, 백업한 관리 파일과 해당 시점의 manifest를 함께 복원합니다. 부분 제거 후 다른 도구의 최신 기록을 옛 manifest로 덮어쓰지 마세요. 이전 설치기는 v1 manifest를 해석할 수 없습니다.

설치·제거는 로그인과 로컬 모델 검증을 지우지 않습니다. 기기를 옮길 때 키·사용량·검증 파일은 복사하지 마세요.

### 보조 판단은 나중에 추가해도 됩니다

처음에는 별도 판단 API 없이 진행해도 됩니다. 기존 Jev 또는 OpenAI API 인증이 있으면 [보조 판단 안내](../skills/orca-team/references/decision.md)의 `decision.py status`로 확인하세요. 기본 auto는 Jev 우선이며 OpenAI만 설정되어 있으면 GPT Decisions를 사용합니다. 모두 없으면 조정자가 판단합니다. Jev 설정은 [기존 안내](../skills/orca-team/references/jev.md)를 따르고 OpenAI는 OPENAI_API_KEY 환경변수를 사용합니다. Codex 로그인만으로 이 API 인증이 되지는 않습니다. 키를 채팅이나 설정 파일에 넣지 마세요.

config.json의 `decision.provider`를 auto·jev·openai·none 중 선택하거나 현재 요청의 제공자를 `--provider`로 지정합니다. 호출 전 전송 발췌와 auto의 대체 전송 가능성을 알립니다. auto에서 Jev 실패 시 설정된 GPT에 한 번 대체 요청하며, 명시 제공자는 전환하지 않습니다. 이후 실패하면 일반 도구와 조정자 판단으로 계속 진행합니다.

## 선택 사항: 사용량에 맞춰 배정하기

첫 프로필 검증 이후 `python3 kit.py usage refresh`와 `python3 kit.py usage show`로 현재 조회 상태를 확인하세요. 전환할 대안은 [사용량 안내](USAGE.md)에 따라 로컬 설정에 추가합니다. 다른 도구의 사용량을 모른다면 그대로 미확인으로 두세요.
