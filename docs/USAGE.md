# 남은 사용량에 따라 작업 배정하기

사용량 기록은 **다음 작업자를 배정할 여유가 있는지** 판단하는 데 씁니다. 실행 중인 작업이나 조정자의 모델은 바꾸지 않습니다.

| 도구 | 이번 버전의 조회 |
|---|---|
| Codex | 공식 App Server account/read 및 account/rateLimits/read로 자동 조회 |
| Claude | Orca `account list --json`의 rateLimits로 자동 조회(계정이 보고한 창 기준) |
| AGY | Orca `account list --json`의 rateLimits로 자동 조회(모델 그룹별 5시간·주간) |
| Grok | Orca `account list --json`의 `rateLimits.grok`로 자동 조회. 보고된 창만 사용 |
| OpenCode | 자동 조회 없음. unknown으로 두고 필요하면 `usage set`으로 수동 관찰 |
| Pi | 자동 조회 없음. unknown으로 두고 필요하면 `usage set`으로 수동 관찰 |
| OMP | 자동 조회 없음. unknown으로 두고 필요하면 `usage set`으로 수동 관찰 |

Claude·AGY·Grok 값은 Orca가 작업자를 실행하는 활성 계정 기준으로 Orca가 주기적으로 갱신한 집계입니다. 기록 시각은 조회 시각이 아니라 Orca의 갱신 시각(updatedAt)이므로, Orca가 5분 넘게 갱신하지 못하면 미확인으로 처리됩니다. Orca가 상태 오류를 보고하면 해당 도구의 이전 관찰을 배정에 쓰지 않습니다. 같은 계정·그룹·기간에 유효한 수동 입력과 자동 결과가 함께 있으면 더 낮은 잔여량을 사용합니다. 새 갱신보다 늦게 끝난 이전 요청은 그 결과를 덮어쓰지 않습니다.

```sh
python3 kit.py usage refresh              # codex, claude, agy, grok 자동 갱신; opencode, pi, omp는 unknown
python3 kit.py usage refresh --agent agy  # 하나만
python3 kit.py usage show
python3 kit.py usage show --json
python3 kit.py route --task-type design
```

조정자는 새 작업자 배정 직전에 refresh를 호출합니다. route는 최근 로컬 기록만 읽고 네트워크 호출을 하지 않습니다. 기본 5분이 지난 기록, 리셋 시각이 지난 기록은 미확인으로 처리합니다. 리셋 예정 시각이 지났다고 잔여량을 100%로 바꾸지 않습니다.

## 선택 기준

| 조회 결과 | 새 작업 배정 |
|---|---|
| 모든 관련 한도 잔여량이 20% 초과 | 기존 프로필 유지 |
| 하나라도 20% 이하 | 승인된 대안 중 별도 한도의 여유가 확인된 검증 프로필을 우선 |
| 하나라도 5% 이하 | 적절한 대안이 없으면 blocked |
| 미확인 | 여유로 계산하지 않으며 확인된 보호 구간은 유지 |

예를 들어 Codex 주간 잔여량이 10%이고 agy의 별도 한도가 충분하다면 design 대안으로 등록·검증된 agy 프로필을 고려할 수 있습니다. 같은 계정·그룹을 공유하는 모델끼리 전환해서 한도를 확보할 수는 없습니다.

`usage refresh --json`의 `partial`은 일부 창만 해석됐다는 뜻입니다. 잘못된 창은 `issues`에서, 누락된 필수 그룹은 `usage show --json`의 `missing_groups`에서 확인합니다. 예를 들어 3%가 남은 주간 창과 재설정 시각이 빈 단기 창이 함께 오면 주간 한도 보호를 유지합니다. 계정 조회 자체가 실패하면 이전 계정의 한도를 쓰지 않습니다. Claude·agy·Grok를 동시에 갱신할 때는 실패도 포함해 Orca 집계를 한 번만 요청합니다.

## 대안 설정

기본 경로에서 잔여량에 따라 전환하려면 로컬 config.json의 usage.alternatives에 허용할 프로필을 지정하세요. 조정자 선택과 도구 지정은 해당 작업·도구의 승인 후보를 사용합니다. [모델 부재 시 선택 규칙](ROUTING.md)은 별도로 적용됩니다. config.example.json은 시작점이며 자신의 작업 품질 요구에 맞게 선택합니다.

```json
{
  "usage": {
    "enabled": true,
    "ttl_seconds": 300,
    "conserve_percent": 20,
    "protect_percent": 5,
    "alternatives": {"design": ["review"], "review": ["deep"]}
  }
}
```

각 대안에 실행 검증과 자동 high 상한이 적용됩니다. 기존 `usage.alternatives` 경로의 경우 단순 작업이나 effort 미지원 도구를 제외하면 기존 effort 이상의 대안만 고릅니다. 조정자가 작업별 후보에서 선택할 때는 다른 도구의 effort를 품질 순위로 비교하지 않습니다. 필수 한도 그룹이 지정된 `require_quota` 프로필은 임계값을 꺼도 필수 그룹을 확인할 수 없으면 자동 선택에서 제외합니다.

현재 요청으로 모델/프로필을 명시했다면 자동으로 바꾸지 않습니다. 사용량 때문에 보호된 경우 대안이나 리셋을 안내합니다. 크레딧 구매·리셋 크레딧 소비·로그인 계정 전환은 수행하지 않습니다.

## 수동 입력

계정 별칭에는 이메일 대신 본인만 알아볼 수 있는 비개인 식별자를 사용하세요. 해당 모델 한도 그룹의 이름과 프로필의 quota_groups를 일치시킵니다. 전체 계정에 적용되는 한도는 예약 그룹 account로 입력합니다. 모든 모델에 공통인 한도인지 확인되지 않았다면 account로 입력하지 마세요.

```sh
python3 kit.py usage set --agent agy --account personal-a --group model-pool-a --remaining 35 --window-minutes 300 --resets-at 1900000000
```

위 reset 값은 형식 예시입니다. 실제 화면의 리셋 시간을 Unix 초로 바꿔 입력하세요. 주간은 별도 관찰로 `--window-minutes 10080`을 입력합니다. 프로필 전체 정의에 `"quota_groups": ["model-pool-a"]`를 추가합니다. Codex 기본 그룹은 codex이며 다른 도구는 모델 그룹을 추측하지 않습니다.

수동 입력은 해당 도구의 활성 계정 별칭을 선택합니다. 같은 계정·그룹·기간의 최신 자동 조회가 있으면 유효한 자동 결과가 우선합니다. 자동 조회 실패 시 계정 변경 여부를 확인할 수 없으므로 이전 Codex 계정 관찰을 배정에 사용하지 않습니다. 새로운 수동 입력으로 다시 활성화할 수 있습니다.

## AGY 모델 그룹

실제 그룹 이름은 `usage refresh` 결과에서 확인합니다. 모델명으로 추정하지 말고 `quota_groups`에 지정하세요. 여러 그룹을 쓰면 확인된 잔여량 중 가장 낮은 값을 사용합니다. [기본 프로필별 그룹](../skills/orca-team/scripts/routing.json)을 참고하세요.

## Claude와 Grok

Claude는 기본 그룹과 계정이 보고한 모델별 한도를 구분합니다. Grok은 공유 그룹에서 보고된 창만 사용하며 세션 창이 없으면 주간 창만 기록합니다.

## OpenCode·Pi·OMP

OpenCode·Pi·OMP는 Orca의 자동 쿼터 집계 대상이 아닙니다. `usage refresh`는 세 도구에 대해 `unknown`을 반환하며, unknown은 여유라는 뜻이 아닙니다. 수동 관찰을 사용하려면 프로필에 `quota_groups`를 지정하고 같은 그룹 이름으로 `usage set`을 실행합니다.

```sh
python3 kit.py usage set --agent opencode --account local --group opencode-models --remaining 80 --window-minutes 300 --resets-at 1900000000
python3 kit.py usage set --agent pi --account local --group pi-models --remaining 80 --window-minutes 300 --resets-at 1900000000
python3 kit.py usage set --agent omp --account local --group omp-models --remaining 80 --window-minutes 300 --resets-at 1900000000
```

수동 관찰이 없으면 자동 대안 전환은 일어나지 않지만, 알려진 보호 한도가 없으므로 검증된 프로필의 선택 자체는 가능합니다. OpenCode는 effort를 지원하지 않으므로 effort 기반 대안 비교에서 제외됩니다.

## 데이터와 한계

usage.json은 로컬 설정 디렉토리에만 저장합니다. 자동 조회에서 계정 식별자가 있으면 해시를 사용합니다. 공급자가 식별자를 주지 않으면 도구별 기본 라벨을 쓰므로 계정 변경을 구분하지 못할 수 있습니다. 수동 입력은 로컬에 그대로 남으므로 개인정보가 없는 라벨을 사용하세요. 수동 관찰도 다른 컴퓨터에 복사하지 마세요. 공급자가 보고한 실제 기간만 표시하며 5시간·주간 창이 모두 있다고 가정하지 않습니다.

한도 값은 실행 중에도 바뀔 수 있습니다. 매 작업자 배정 전에도 갱신하지만 작업 비용 예약이나 한도 소진 방지를 보장하지 않습니다. low effort의 절약률이나 서로 다른 모델의 토큰 비용을 추정하지 않습니다. 사용량 계산은 일반 코드로 처리하고 계정·구독 사용량을 Jev나 GPT Decisions로 보내지 않습니다.
