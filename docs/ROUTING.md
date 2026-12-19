# 작업별 모델과 effort

스킬과 저장소가 공통으로 사용하는 [선택·검증 규칙](../skills/orca-team/references/routing.md)과 [기본 프로필·후보 원본](../skills/orca-team/scripts/routing.json)을 참고하세요. 아래 명령은 저장소 루트 기준입니다. Windows에서는 `py -3 kit.py`로 실행합니다.

## 작업별 후보 선택

```sh
python3 kit.py models refresh --agent agy
python3 kit.py models list --agent agy
python3 kit.py usage refresh --agent agy --json
python3 kit.py route --task-type review --candidates --implementation-agent codex
python3 kit.py route --task-type review --agent agy
```

도구만 지정한 경우 마지막 명령으로 해당 도구 안에서 승인된 검증 조합을 찾습니다. 프로필이나 모델을 지정했다면 해당 값을 보존합니다. `status`, `rejected`, `verification`, `verified_efforts`와 `usage`를 함께 보세요. 검토와 구현이 다른 도구에서 같은 모델을 썼다면 `independence.tool`이 true여도 `independence.model`은 false일 수 있습니다. 알 수 없는 값은 null입니다.

## OpenCode·Pi·OMP 로컬 프로필

[도구별 로컬 설정 예시](../skills/orca-team/references/routing.md#4-도구별-설정)에 따라 실제 계정에서 확인한 모델 ID로 `profiles`와 `candidates`를 설정하세요. 예시에 있는 `omp-review`를 등록한 뒤 아래 명령으로 확인합니다.

```sh
python3 kit.py models refresh --agent omp
python3 kit.py setup --agent omp --profile omp-review --effort high --json
python3 kit.py route --task-type review --agent omp
```

## 검증 기록 등록

[읽기 전용 시험 절차](../skills/orca-team/references/routing.md#2-검증-기록-등록)를 따릅니다. 검증이 유효해도 [사용량 보호](USAGE.md)가 적용될 수 있습니다. 이 경우 다시 시험하지 말고 재설정 시각과 승인된 대안을 확인하세요.
