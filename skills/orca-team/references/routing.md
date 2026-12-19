# 작업별 모델과 effort

설치본에서는 스킬 루트에서 `python3 scripts/kit.py`를 사용한다. 저장소 루트에서는 `python3 kit.py`, Windows에서는 `py -3`로 실행한다. 도구 ID와 모델·effort·한도 그룹·작업별 승인 후보의 원본은 [routing.json](../scripts/routing.json)이다. 현재 요청을 우선하고 로컬 `~/.config/orca-orchestration-kit/config.json`을 적용한 결과는 `route --candidates`로 확인한다.

## 1. 실행 위치와 모델 확인

```sh
python3 scripts/kit.py doctor
python3 scripts/kit.py models refresh --agent agy --json
python3 scripts/kit.py models list --agent agy --json
python3 scripts/kit.py usage refresh --agent agy --json
python3 scripts/kit.py setup --agent agy --json
```

- `doctor`는 CLI 존재와 도움말, Orca 런타임 연결, 조정자 터미널 연결, Claude 권한 확인 상태를 보고한다. `coordinator_terminal=unknown`이면 현재 Run을 만들 수 있는지 Orca에서 확인한다. 같은 경로의 여러 공간 중 하나를 임의로 고르지 않는다.
- `models refresh`는 로컬 Orca의 설치·모델 목록을 조회한다. agy와 OMP는 각각 `agy models`, `omp models --json --no-extensions`도 대조한다. `models list`와 `route`는 저장된 목록만 읽는다. 설치된 도구라도 계정·작업 공간에 따라 지원 목록이 다를 수 있다.
- `model-catalog.json`에는 출처, 조회 시각, 모델 ID, effort와 관측된 별칭 해석만 저장한다. 24시간 이내의 유효한 목록에서 `missing` 또는 `unsupported_effort`가 확인되면 해당 조합을 차단한다. `unknown`, `discovery_failed`, `stale`는 부재의 증거로 쓰지 않는다. 작업 공간에 종속된 목록은 조회한 공간에서만 적용한다. `workspace_changed`이면 그 공간에서 다시 조회한다. 최신 Orca 설치 목록의 `not_installed`는 해당 도구로 실행할 수 없다는 뜻이다.
- `setup`의 `profiles`는 호환용 ready/blocked 요약이다. `profile_details`에서 `verification`, `catalog`, `usage`, `status`를 따로 읽는다. 보호 중인 검증에는 재설정 시각을 안내한다. 모델이 없으면 같은 도구의 승인 후보부터 검토한다. 도구·모델을 직접 지정한 사용자에게는 변경이 필요한 이유를 알린다.

## 2. 검증 기록 등록

1. 대상 도구를 설치하고 로그인과 작업 공간을 확인한다. `setup --agent <도구> --profile <이름> --json`을 실행한다. 별도 flag effort를 시험할 때만 `--effort`를 추가한다.
2. 해당 프로필에 `bootstrap_args`가 있고 알려진 보호 한도가 없을 때만 한 번의 작은 읽기 전용 Task에 사용한다. `bootstrap_task`를 참고해 대상 경로와 확인할 한 줄을 명세한다. 일반 구현·검토를 검증에 끼워 넣지 않는다.
3. 성공한 완료 보고와 `worker-show --full`의 실제 작업 공간·도구·모델·effort를 대조한다. `verify_args`의 `<dispatchId>`를 실제 값으로 바꿔 등록한다.

```sh
python3 scripts/kit.py verify-profile --profile gemini-neon --dispatch "$DISPATCH_ID" --observation-id "$OBSERVATION_ID"
```

Orca가 작업 시작 시각을 초 단위로 보고하므로 `setup`이 `bootstrap_args`를 제공할 때는 관찰 시각 다음 초까지 최대 1초 기다린다. 관찰보다 먼저 시작한 작업은 검증에 사용할 수 없다.

`setup-observations.json`은 도구별 최근 64개 관찰을 보관한다. ID 생략 시 시작 시각 이전의 가장 최근 관찰을 찾고, 해당 이력이 없으면 이전 형식의 `setup-observation.json`도 읽는다. 실행 파일 경로·크기·수정 시각과 로컬 성공 영수증이 일치해야 한다. 등록은 실제 완료 시각부터 7일간 유효하다. 같은 영수증으로 연장할 수 없다. 실행 파일 또는 확인 가능한 별칭 매핑이 바뀌면 다시 검증한다. 등록 후에도 메시지 처리와 세션 회수가 필요하다.

## 3. 작업별 후보 선택

```sh
python3 scripts/kit.py route --task-type review --candidates --implementation-agent codex
python3 scripts/kit.py route --task-type review --agent claude
python3 scripts/kit.py route --task-type review --select-profile gemini-neon --selection-reason "구현과 다른 도구로 회귀 조건 검토" --implementation-agent codex
```

- `simple`, `implementation`, `test`, `design`, `debug`, `review`를 지원한다. `--complexity complex`는 검토 외의 기본 경로로 `deep`을 사용한다. 직접 선택이 없는 기본 경로에서 최신 목록이 모델·effort 부재를 확인하면 그 작업의 승인 후보 중 검증·한도·effort 조건을 통과한 조합을 선택한다. 일반적인 검증 누락에서는 프로필의 명시적 `fallback`만 따라간다.
- 사용자 요청이 `--agent`뿐이면 그 도구의 승인된 후보 안에서 결정한다. 명시한 모델·프로필은 자동으로 바꾸지 않는다. 같은 모델의 effort를 바꿔도 해당 한도 그룹을 유지한다. 미검증·충돌·보호 상태라면 `blocked`로 중단한다.
- 조정자가 `--select-profile`을 쓸 때는 `--selection-reason`을 함께 전달한다. `verified_efforts`는 검증된 자동 선택 범위이며 기본 effort의 `verification_status`와 다를 수 있다. 자동 및 조정자 선택은 low, medium, high까지만 허용한다. 사용자가 높은 effort를 직접 지정한 경우 이미 검증된 조합만 사용할 수 있고, 보호 한도를 피하려고 같은 높은 effort로 자동 이동하지 않는다. 도구 간 effort를 성능 순위로 해석하지 않는다.
- 배정 직전 사용량을 갱신한다. 기본 보호 구간은 5% 이하, 절약 구간은 20% 이하다. 여유를 이유로 바꿀 때는 겹치지 않는 별도 한도에서 충분한 잔여량이 확인되어야 한다. 필수 그룹이 있는 `require_quota`는 일반 임계값을 꺼도 자동 선택 시 적용한다. 사용량 미확인은 여유가 아니다.
- 기존 단일 경로의 한도 대체는 `usage.alternatives`로 지정한다. 상향 시에는 이 목록을 적용하지 않는다.
- 검토에 `--implementation-agent`를 전달한다. `review_independence`는 도구 기준이다. 관찰한 `--implementation-model`, `--implementation-provider`가 있으면 `independence`의 도구·모델·공급자를 함께 본다. false는 중복, null은 미확인이다. 별칭은 공급자 응답이나 실제 세션 관측값과 구분한다.
- `ready`의 `launch_args` 배열을 인자 단위로 전달한다. 셸 문자열로 재조합하지 않는다. `blocked`이면 `reason`, `rejected`, `excluded_reasons`, `usage_reason`을 확인한다. 모델이 바뀌면 새 작업자를 시작한다.

## 4. 도구별 설정

| 도구 | 확인할 점 |
|---|---|
| Codex · Claude · Grok | 내장 프로필을 우선 확인한다. Claude의 Fable은 전용 한도 보고가 자동 선택 조건이다. Grok은 보고된 창만 사용한다. |
| agy | Orca ID는 `antigravity`다. `embedded`는 모델 ID에 effort가 포함되어 별도 flag가 없다. `flag`는 기본 ID와 effort를 전달한다. 두 표현의 실행 검증을 서로 복사하지 않는다. |
| OpenCode | `opencode models`에서 확인한 provider/model을 기존 작업 공간에서 사용한다. `effort_mode=none`, `effort=default`로 두고 effort를 전달하지 않는다. |
| Pi · OMP | `pi --list-models` 또는 `omp models`에서 확인한 selector를 사용한다. `effort_mode=flag`로 두고 지원되는 effort를 확인한다. |

OpenCode·Pi·OMP는 계정별 로컬 프로필이 필요하다. 예시의 selector를 실제 확인한 값으로 바꾼다. `profiles`는 이름별 정의 전체를 교체하고 `candidates`는 지정한 작업의 목록 전체를 교체한다. `routes`는 기본 프로필을 지정한다. 기본 경로는 목록에 자동 포함된다. 기존 `models`와 `efforts`는 라우팅 밖에서만 적용한다.

```json
{
  "profiles": {
    "omp-review": {
      "agent": "omp",
      "model": "provider/model",
      "effort": "high",
      "effort_mode": "flag"
    }
  },
  "candidates": {
    "review": ["omp-review", "claude-sonnet", "gemini-neon", "deep"]
  }
}
```

## 5. 한 번의 품질 상향

```sh
python3 scripts/kit.py route --task-type implementation --prior previous-route.json --failure quality --settled
```

이전 ready JSON 원본을 보존한다. 조정자가 종료를 확인한 뒤에만 `--settled`를 쓴다. 이전 작업의 명시 지정, 이미 상향한 기록, 불완전한 이력, 인증·네트워크·설치 실패는 상향 조건을 충족하지 않는다. 승인된 `upgrade`와 high 상한을 지킨다. [선택형 보조 판단](decision.md)은 실행 권한과 완료 증거로 쓸 수 없다.
